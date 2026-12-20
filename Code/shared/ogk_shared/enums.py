from enum import StrEnum


class EventType(StrEnum):
    app_start = "app_start"
    app_stop = "app_stop"
    domain_query = "domain_query"
    blocked_app = "blocked_app"
    blocked_domain = "blocked_domain"
    quota_warning = "quota_warning"
    locked = "locked"
    unlock_request = "unlock_request"
    override_granted = "override_granted"


class CommandType(StrEnum):
    lock_now = "lock_now"
    unlock = "unlock"
    cancel_unlock = "cancel_unlock"
    extend_minutes = "extend_minutes"
    erase_cache = "erase_cache"


class RequestType(StrEnum):
    extend_time = "extend_time"
    unblock_mistake = "unblock_mistake"


class RequestStatus(StrEnum):
    pending = "pending"
    approved = "approved"
    denied = "denied"


class Role(StrEnum):
    parent = "parent"
    child_view = "child-view"
    admin = "admin"


class Category(StrEnum):
    education = "education"
    entertainment = "entertainment"
    social = "social"
    game = "game"
    restricted = "restricted"
    uncategorized = "uncategorized"
