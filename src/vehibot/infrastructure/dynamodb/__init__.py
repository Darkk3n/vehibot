"""DynamoDB adapters: the single `vehibot-${Env}` table behind the persistence ports."""

from vehibot.infrastructure.dynamodb.repositories import (
    DynamoDocumentRepository,
    DynamoDueItemsQuery,
    DynamoEventRepository,
    DynamoOwnerRepository,
    DynamoPlanRepository,
    DynamoVehicleRepository,
)
from vehibot.infrastructure.dynamodb.table import DynamoTable

__all__ = [
    "DynamoDocumentRepository",
    "DynamoDueItemsQuery",
    "DynamoEventRepository",
    "DynamoOwnerRepository",
    "DynamoPlanRepository",
    "DynamoTable",
    "DynamoVehicleRepository",
]
