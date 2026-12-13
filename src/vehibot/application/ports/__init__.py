"""Ports: the contract between use cases and infrastructure. Agreed in a PR before either side
builds on them (CLAUDE.md, Team)."""

from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.conversation import (
    ChatChannel,
    ChatTurn,
    ConversationStore,
    LlmClient,
    LlmReply,
    ToolCall,
)
from vehibot.application.ports.repositories import (
    DocumentRepository,
    DueItemsQuery,
    EventRepository,
    OwnerRepository,
    PlanRepository,
    VehicleRepository,
)
from vehibot.application.ports.security import AuditEntry, AuditLog, FieldCipher
from vehibot.application.ports.system import AppLogger, Clock, IdGenerator

__all__ = [
    "AppLogger",
    "AuditEntry",
    "AuditLog",
    "ChatChannel",
    "ChatTurn",
    "Clock",
    "ConversationStore",
    "DocumentRepository",
    "DueItemsQuery",
    "EventRepository",
    "FieldCipher",
    "IdGenerator",
    "LlmClient",
    "LlmReply",
    "OwnerRepository",
    "PlanRepository",
    "RequestContext",
    "ToolCall",
    "VehicleRepository",
]
