# AWS Architecture Icons

Official [AWS Architecture Icons](https://aws.amazon.com/architecture/icons/), release **2025-07-31** (`Asset-Package_07312025`). AWS lets customers and partners use them to make architecture diagrams; they are unmodified here, only renamed.

Only the icons the main [README](../../../README.md) and [`architecture.svg`](../architecture.svg) use are committed, not the full package (over 8,000 files). To add one, download the package from the page above, copy the SVG here with a short name, and list it below. After changing an icon used in the diagram, run `make diagram`.

| File | Source in the package |
|---|---|
| `api-gateway.svg` | `Arch_Networking-Content-Delivery/64/Arch_Amazon-API-Gateway_64.svg` |
| `bedrock.svg` | `Arch_Artificial-Intelligence/64/Arch_Amazon-Bedrock_64.svg` |
| `budgets.svg` | `Arch_Cloud-Financial-Management/64/Arch_AWS-Budgets_64.svg` |
| `cloudformation.svg` | `Arch_Management-Governance/64/Arch_AWS-CloudFormation_64.svg` |
| `cloudfront.svg` | `Arch_Networking-Content-Delivery/64/Arch_Amazon-CloudFront_64.svg` |
| `cloudtrail.svg` | `Arch_Management-Governance/64/Arch_AWS-CloudTrail_64.svg` |
| `cloudwatch.svg` | `Arch_Management-Governance/64/Arch_Amazon-CloudWatch_64.svg` |
| `dynamodb.svg` | `Arch_Database/64/Arch_Amazon-DynamoDB_64.svg` |
| `eventbridge.svg` | `Arch_App-Integration/64/Arch_Amazon-EventBridge_64.svg` |
| `iam.svg` | `Arch_Security-Identity-Compliance/64/Arch_AWS-Identity-and-Access-Management_64.svg` |
| `kms.svg` | `Arch_Security-Identity-Compliance/64/Arch_AWS-Key-Management-Service_64.svg` |
| `lambda.svg` | `Arch_Compute/64/Arch_AWS-Lambda_64.svg` |
| `s3.svg` | `Arch_Storage/64/Arch_Amazon-Simple-Storage-Service_64.svg` |
| `sqs.svg` | `Arch_App-Integration/64/Arch_Amazon-Simple-Queue-Service_64.svg` |
| `systems-manager.svg` | `Arch_Management-Governance/64/Arch_AWS-Systems-Manager_64.svg` |
| `cloudwatch-logs.svg` | `Res_Management-Governance/Res_Amazon-CloudWatch_Logs_48.svg` |
| `data-encryption-key.svg` | `Res_Security-Identity-Compliance/Res_AWS-Identity-Access-Management_Data-Encryption-Key_48.svg` |
| `dynamodb-table.svg` | `Res_Database/Res_Amazon-DynamoDB_Table_48.svg` |
| `encrypted-data.svg` | `Res_Security-Identity-Compliance/Res_AWS-Identity-Access-Management_Encrypted-Data_48.svg` |
| `eventbridge-scheduler.svg` | `Res_Application-Integration/Res_Amazon-EventBridge_Scheduler_48.svg` |
| `iam-permissions.svg` | `Res_Security-Identity-Compliance/Res_AWS-Identity-Access-Management_Permissions_48.svg` |
| `iam-role.svg` | `Res_Security-Identity-Compliance/Res_AWS-Identity-Access-Management_Role_48.svg` |
| `iam-temporary-credential.svg` | `Res_Security-Identity-Compliance/Res_AWS-Identity-Access-Management_Temporary-Security-Credential_48.svg` |
| `lambda-function.svg` | `Res_Compute/Res_AWS-Lambda_Lambda-Function_48.svg` |
| `s3-bucket.svg` | `Res_Storage/Res_Amazon-Simple-Storage-Service_Bucket_48.svg` |
| `sqs-queue.svg` | `Res_Application-Integration/Res_Amazon-Simple-Queue-Service_Queue_48.svg` |
| `ssm-parameter-store.svg` | `Res_Management-Governance/Res_AWS-Systems-Manager_Parameter-Store_48.svg` |
| `client.svg` | `Res_General-Icons/Res_48_Light/Res_Client_48_Light.svg` |
| `users.svg` | `Res_General-Icons/Res_48_Light/Res_Users_48_Light.svg` |
| `users-dark.svg` | `Res_General-Icons/Res_48_Dark/Res_Users_48_Dark.svg` |
| `group-aws-cloud.svg` | `Architecture-Group-Icons_07312025/AWS-Cloud-logo_32.svg` |
| `group-region.svg` | `Architecture-Group-Icons_07312025/Region_32.svg` |

Service icons (`Arch_*`) come from `Architecture-Service-Icons_07312025/`, resource and general icons (`Res_*`) from `Resource-Icons_07312025/`.

`users.svg` and `client.svg` are the light-background variants (dark glyphs), for `architecture.svg`, which has a white background. In the README, a general icon goes inside `<picture>` with its `-dark` variant for GitHub's dark theme; service and resource icons read well in both themes as they are.
