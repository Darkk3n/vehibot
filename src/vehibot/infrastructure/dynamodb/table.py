"""Single-table access shared by every repository (docs/data-model.md).

This is the only place that writes the audit attributes (createdAt/By, updatedAt/By, version,
source, requestId, deletedAt) and enforces optimistic locking. Repositories map entities to
plain attribute dicts and back; use cases never see any of this.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from vehibot.application.errors import AlreadyExistsError, NotFoundError, VersionConflictError
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.system import Clock
from vehibot.infrastructure.dynamodb.attributes import from_item, to_attribute, to_item

# Attributes only this module may set. Repositories passing one of them is a bug.
AUDIT_ATTRIBUTES = frozenset(
    {"createdAt", "createdBy", "updatedAt", "updatedBy", "version", "source", "requestId"}
)
KEY_ATTRIBUTES = frozenset({"PK", "SK"})
DELETED_AT = "deletedAt"
TTL_ATTRIBUTE = "ttl"  # epoch seconds; the table's TimeToLiveSpecification
GSI1 = "GSI1"


@dataclass(frozen=True, slots=True)
class Key:
    pk: str
    sk: str

    def to_dynamo(self) -> dict[str, Any]:
        return to_item({"PK": self.pk, "SK": self.sk})


@dataclass(frozen=True, slots=True)
class Put:
    """One item of a transactional create."""

    key: Key
    attributes: Mapping[str, object]
    created_by: str | None = None  # overrides ctx.actor_label (owner registration)


class DynamoTable:
    def __init__(self, client: Any, table_name: str, clock: Clock) -> None:
        """`client` is a boto3 `dynamodb` client, created once per Lambda container."""
        self._client = client
        self._name = table_name
        self._clock = clock

    # ------------------------------------------------------------------ reads
    def get(self, key: Key) -> dict[str, Any] | None:
        """The live item, or None if it is missing or soft-deleted."""
        response = self._client.get_item(
            TableName=self._name, Key=key.to_dynamo(), ConsistentRead=True
        )
        raw = response.get("Item")
        if raw is None:
            return None
        item = from_item(raw)
        return None if DELETED_AT in item else item

    def query_prefix(
        self, pk: str, sk_prefix: str, *, newest_first: bool = False, limit: int | None = None
    ) -> list[dict[str, Any]]:
        """Live items of one partition whose SK starts with `sk_prefix`."""
        found: list[dict[str, Any]] = []
        request: dict[str, Any] = {
            "TableName": self._name,
            "KeyConditionExpression": "PK = :pk AND begins_with(SK, :prefix)",
            "FilterExpression": "attribute_not_exists(deletedAt)",
            "ExpressionAttributeValues": to_item({":pk": pk, ":prefix": sk_prefix}),
            "ScanIndexForward": not newest_first,
        }
        for item in self._pages(request):
            found.append(item)
            if limit is not None and len(found) >= limit:
                break
        return found

    def query_due(self, start_sk: str, end_sk: str) -> list[dict[str, Any]]:
        """Sparse GSI1 (`GSI1PK = DUE`), inclusive range on GSI1SK. The only cross-owner read."""
        request: dict[str, Any] = {
            "TableName": self._name,
            "IndexName": GSI1,
            "KeyConditionExpression": "GSI1PK = :due AND GSI1SK BETWEEN :start AND :end",
            "FilterExpression": "attribute_not_exists(deletedAt)",
            "ExpressionAttributeValues": to_item(
                {":due": "DUE", ":start": start_sk, ":end": end_sk}
            ),
        }
        return list(self._pages(request))

    def _pages(self, request: dict[str, Any]) -> Iterator[dict[str, Any]]:
        while True:
            response = self._client.query(**request)
            for raw in response.get("Items", []):
                yield from_item(raw)
            last = response.get("LastEvaluatedKey")
            if not last:
                return
            request = {**request, "ExclusiveStartKey": last}

    # ----------------------------------------------------------------- writes
    def create(
        self,
        key: Key,
        attributes: Mapping[str, object],
        ctx: RequestContext,
        *,
        replace_if: Mapping[str, object] | None = None,
    ) -> int:
        """Put a new item at version 1. Fails with AlreadyExistsError if the key is taken.

        With `replace_if`, an existing item whose attributes all equal those values is replaced
        instead (a fresh item at version 1). Used by the webhook dedupe, which can only put.
        """
        self._check_attributes(attributes)
        condition: dict[str, Any] = {"ConditionExpression": "attribute_not_exists(PK)"}
        if replace_if:
            names = {f"#r{i}": name for i, name in enumerate(replace_if)}
            values = {f":r{i}": value for i, value in enumerate(replace_if.values())}
            matches = " AND ".join(f"#r{i} = :r{i}" for i in range(len(replace_if)))
            condition = {
                "ConditionExpression": f"attribute_not_exists(PK) OR ({matches})",
                "ExpressionAttributeNames": names,
                "ExpressionAttributeValues": to_item(values),
            }
        try:
            self._client.put_item(
                TableName=self._name,
                Item=self._new_item(key, attributes, ctx, ctx.actor_label),
                **condition,
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            raise AlreadyExistsError("The item already exists") from None
        return 1

    def create_all(self, puts: Sequence[Put], ctx: RequestContext) -> None:
        """Create several items in one transaction; none is written if any key is taken."""
        actions = []
        for put in puts:
            self._check_attributes(put.attributes)
            created_by = put.created_by or ctx.actor_label
            actions.append(
                {
                    "Put": {
                        "TableName": self._name,
                        "Item": self._new_item(put.key, put.attributes, ctx, created_by),
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                }
            )
        try:
            self._client.transact_write_items(TransactItems=actions)
        except self._client.exceptions.TransactionCanceledException as exc:
            # Only a failed condition means "taken"; conflicts and throttling propagate.
            reasons = exc.response.get("CancellationReasons", [])
            if any(r.get("Code") == "ConditionalCheckFailed" for r in reasons):
                raise AlreadyExistsError("The item already exists") from None
            raise

    def update(
        self,
        key: Key,
        attributes: Mapping[str, object],
        expected_version: int,
        ctx: RequestContext,
    ) -> int:
        """Set the given attributes (None removes one) and bump the version.

        Fails with NotFoundError if the item is missing or soft-deleted, and with
        VersionConflictError if its version is not `expected_version`.
        """
        self._check_attributes(attributes)
        names: dict[str, str] = {"#version": "version"}
        values: dict[str, object] = {
            ":expected": expected_version,
            ":one": 1,
            ":updatedAt": self._clock.now().isoformat(),
            ":updatedBy": ctx.actor_label,
            ":source": ctx.source.value,
            ":requestId": ctx.request_id,
        }
        sets = [
            "#version = #version + :one",
            "updatedAt = :updatedAt",
            "updatedBy = :updatedBy",
            "#source = :source",
            "requestId = :requestId",
        ]
        names["#source"] = "source"
        removes: list[str] = []
        for i, (name, value) in enumerate(attributes.items()):
            names[f"#a{i}"] = name
            if value is None:
                removes.append(f"#a{i}")
            else:
                sets.append(f"#a{i} = :a{i}")
                values[f":a{i}"] = value
        expression = "SET " + ", ".join(sets)
        if removes:
            expression += " REMOVE " + ", ".join(removes)
        try:
            self._client.update_item(
                TableName=self._name,
                Key=key.to_dynamo(),
                UpdateExpression=expression,
                ConditionExpression=(
                    "attribute_exists(PK) AND attribute_not_exists(deletedAt) "
                    "AND #version = :expected"
                ),
                ExpressionAttributeNames=names,
                ExpressionAttributeValues={k: to_attribute(v) for k, v in values.items()},
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            if self.get(key) is None:
                raise NotFoundError("The item does not exist") from None
            raise VersionConflictError("The item changed since it was read") from None
        return expected_version + 1

    def soft_delete(self, key: Key, expected_version: int, ctx: RequestContext) -> None:
        """Mark the item deleted and drop its own GSI1 keys (dependent items: see callers)."""
        self.update(
            key,
            {DELETED_AT: self._clock.now().isoformat(), "GSI1PK": None, "GSI1SK": None},
            expected_version,
            ctx,
        )

    # ---------------------------------------------------------------- helpers
    def _new_item(
        self, key: Key, attributes: Mapping[str, object], ctx: RequestContext, created_by: str
    ) -> dict[str, Any]:
        now = self._clock.now().isoformat()
        return to_item(
            {
                **attributes,
                "PK": key.pk,
                "SK": key.sk,
                "createdAt": now,
                "createdBy": created_by,
                "updatedAt": now,
                "updatedBy": created_by,
                "version": 1,
                "source": ctx.source.value,
                "requestId": ctx.request_id,
            }
        )

    @staticmethod
    def _check_attributes(attributes: Mapping[str, object]) -> None:
        reserved = (AUDIT_ATTRIBUTES | KEY_ATTRIBUTES).intersection(attributes)
        if reserved:
            raise ValueError(f"Repositories may not set {sorted(reserved)}")
