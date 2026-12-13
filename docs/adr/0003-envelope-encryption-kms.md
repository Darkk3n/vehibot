# 0003 Envelope encryption with KMS for sensitive fields

Status: accepted (Stage 3)

## Context

Plates, VIN, policy numbers and registration card numbers identify a person and their car. They must be unreadable in the table, in backups and to people with console access, and readable only by the engine when it answers the owner. KMS `Encrypt` per value would cost one KMS call per field on every read and write, and the account's KMS request quota is shared.

## Decision

- One symmetric KMS key per environment (`alias/vehibot-${Env}-field`), rotation on, retained on stack delete.
- Envelope encryption: AES-256-GCM locally with a KMS data key; the encrypted data key travels with the ciphertext (format in `docs/data-model.md`).
- Encryption context `{app: vehibot, field, owner}`, also used as GCM associated data. The permissions boundary only allows KMS calls with `app=vehibot`.
- Data keys cached in the Lambda container (5 minutes, 1,000 uses), per field and owner.
- The key policy grants `GenerateDataKey`/`Decrypt` only to the engine role (the web chat role joins when it exists). People can manage and rotate the key, never decrypt.
- Every reveal writes an audit entry before decrypting.
- Implemented with `cryptography` (AESGCM) instead of the AWS Encryption SDK: four fields, one key, no multi-key or streaming needs, and a much smaller package.

## Consequences

- Most messages cost zero or one KMS call per field.
- A leaked table export or a console user sees only ciphertext and `vin_last4`.
- Deleting the key makes every stored value unreadable, so the key is retained and deletion is a deliberate, scheduled step after the hackathon.
- Changing the blob format needs a new version byte; version 1 must stay readable.
- Only `vehibot-cfn-exec-role` may change the key policy. If that role were deleted and recreated, the key policy would no longer trust it (KMS binds principals to the role's unique id) and the key could only be fixed with AWS Support. The bootstrap stack has termination protection; never replace that role.
- The key policy names the engine role. On the very first deploy of a stack, KMS can reject a role created seconds earlier (IAM eventual consistency). If `FieldKey` fails with `MalformedPolicyDocumentException` on a first deploy, wait a minute and deploy again.
- A failed reveal writes a second audit entry (`reveal_failed`, with the error type), and the reply shows `[dato no disponible]` for that value instead of failing the whole message.
