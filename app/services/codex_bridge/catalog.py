"""Which Codex app-server methods the panel may call, and on whose behalf.

Left out on purpose: whatever starts a turn or rewrites a thread's history
(turns, the native queue, review, fork, revert, archive, and setting a goal,
which makes Codex continue with turns of its own). The server owns the turn
lifecycle and its own copy of the messages, and a call that went around it
would leave the two out of step.
"""

from dataclasses import dataclass
from enum import StrEnum


class Access(StrEnum):
    OWN_THREAD = "own_thread"
    # The caller's own thread, for an administrator only: the call runs a
    # shell outside the sandbox, changes where turns run, or spends tokens.
    ADMIN_THREAD = "admin_thread"
    ADMIN = "admin"

    @property
    def needs_admin(self) -> bool:
        return self is not Access.OWN_THREAD

    @property
    def needs_thread(self) -> bool:
        return self is not Access.ADMIN


@dataclass(frozen=True)
class Rule:
    access: Access
    # A thread is not changed under a turn that is reading it.
    idle_only: bool = False


class BridgeMethod(StrEnum):
    THREAD_GOAL_GET = "thread/goal/get"
    THREAD_GOAL_CLEAR = "thread/goal/clear"
    THREAD_COMPACT_START = "thread/compact/start"
    THREAD_NAME_SET = "thread/name/set"
    THREAD_MEMORY_READ = "thread/memory/read"
    THREAD_MEMORY_MODE_SET = "thread/memoryMode/set"
    THREAD_BACKGROUND_TERMINALS_LIST = "thread/backgroundTerminals/list"
    THREAD_BACKGROUND_TERMINALS_CLEAN = "thread/backgroundTerminals/clean"
    THREAD_BACKGROUND_TERMINALS_TERMINATE = "thread/backgroundTerminals/terminate"
    THREAD_SETTINGS_UPDATE = "thread/settings/update"
    THREAD_METADATA_UPDATE = "thread/metadata/update"
    THREAD_TURNS_LIST = "thread/turns/list"
    THREAD_SHELL_COMMAND = "thread/shellCommand"
    THREAD_SAMPLE = "thread/sample"
    THREAD_PREDICTION_REQUEST = "thread/prediction/request"
    THREAD_IMAGES_READ = "thread/images/read"
    THREAD_READ_STATE_UPDATE = "thread/readState/update"
    ACCOUNT_READ = "account/read"
    ACCOUNT_USAGE_READ = "account/usage/read"
    ACCOUNT_RATE_LIMITS_READ = "account/rateLimits/read"
    SERVER_DIAGNOSTICS = "server/diagnostics"
    MEMORY_STATUS = "memory/status"
    MEMORY_RESET = "memory/reset"
    SKILLS_LIST = "skills/list"
    SKILLS_CONFIG_WRITE = "skills/config/write"
    SKILLS_EXTRA_ROOTS_SET = "skills/extraRoots/set"
    MCP_SERVER_STATUS_LIST = "mcpServerStatus/list"
    CONFIG_MCP_SERVER_RELOAD = "config/mcpServer/reload"
    MCP_SERVER_TOOL_CALL = "mcpServer/tool/call"
    MCP_SERVER_RESOURCE_READ = "mcpServer/resource/read"
    MCP_SERVER_OAUTH_LOGIN = "mcpServer/oauth/login"
    EXPERIMENTAL_FEATURE_LIST = "experimentalFeature/list"
    EXPERIMENTAL_FEATURE_ENABLEMENT_SET = "experimentalFeature/enablement/set"
    CONFIG_READ = "config/read"
    CONFIG_VALUE_WRITE = "config/value/write"
    CONFIG_BATCH_WRITE = "config/batchWrite"
    CONFIG_REQUIREMENTS_READ = "configRequirements/read"
    COLLABORATION_MODE_LIST = "collaborationMode/list"
    PERMISSION_PROFILE_LIST = "permissionProfile/list"
    HOOKS_LIST = "hooks/list"
    PLUGIN_LIST = "plugin/list"
    PLUGIN_READ = "plugin/read"
    PLUGIN_SEARCH = "plugin/search"
    PLUGIN_INSTALL = "plugin/install"
    PLUGIN_UNINSTALL = "plugin/uninstall"
    PLUGIN_INSTALLED = "plugin/installed"
    PLUGIN_SKILL_READ = "plugin/skill/read"
    MARKETPLACE_ADD = "marketplace/add"
    MARKETPLACE_REMOVE = "marketplace/remove"
    MARKETPLACE_UPGRADE = "marketplace/upgrade"
    APP_LIST = "app/list"
    APP_INSTALLED = "app/installed"
    APP_READ = "app/read"
    MODEL_PROVIDER_LIST = "modelProvider/list"
    MODEL_PROVIDER_CAPABILITIES_READ = "modelProvider/capabilities/read"
    THREAD_LIST = "thread/list"
    THREAD_LOADED_LIST = "thread/loaded/list"
    THREAD_SEARCH = "thread/search"
    THREAD_SECTION_LIST = "threadSection/list"
    THREAD_SECTION_CREATE = "threadSection/create"
    THREAD_SECTION_UPDATE = "threadSection/update"
    THREAD_SECTION_DELETE = "threadSection/delete"
    PROJECT_LIST = "project/list"
    PROJECT_CREATE = "project/create"
    PROJECT_READ = "project/read"
    PROJECT_UPDATE = "project/update"
    PROJECT_DELETE = "project/delete"
    ROLLOUT_COMPRESS = "rollout/compress"
    FS_READ_FILE = "fs/readFile"
    FS_READ_DIRECTORY = "fs/readDirectory"
    FS_GET_METADATA = "fs/getMetadata"
    FS_WRITE_FILE = "fs/writeFile"
    FS_CREATE_DIRECTORY = "fs/createDirectory"
    FS_REMOVE = "fs/remove"
    FS_COPY = "fs/copy"
    COMMAND_EXEC = "command/exec"
    FUZZY_FILE_SEARCH = "fuzzyFileSearch"
    GIT_DIFF_TO_REMOTE = "gitDiffToRemote"
    ENVIRONMENT_INFO = "environment/info"
    ENVIRONMENT_STATUS = "environment/status"
    THREAD_REALTIME_LIST_VOICES = "thread/realtime/listVoices"
    EXTERNAL_AGENT_CONFIG_DETECT = "externalAgentConfig/detect"


_THREAD_RULES: dict[BridgeMethod, Rule] = {
    BridgeMethod.THREAD_GOAL_GET: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_GOAL_CLEAR: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_COMPACT_START: Rule(Access.OWN_THREAD, idle_only=True),
    BridgeMethod.THREAD_NAME_SET: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_MEMORY_READ: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_MEMORY_MODE_SET: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_BACKGROUND_TERMINALS_LIST: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_BACKGROUND_TERMINALS_CLEAN: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_BACKGROUND_TERMINALS_TERMINATE: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_SETTINGS_UPDATE: Rule(Access.ADMIN_THREAD),
    BridgeMethod.THREAD_METADATA_UPDATE: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_TURNS_LIST: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_SHELL_COMMAND: Rule(Access.ADMIN_THREAD, idle_only=True),
    BridgeMethod.THREAD_SAMPLE: Rule(Access.ADMIN_THREAD, idle_only=True),
    BridgeMethod.THREAD_PREDICTION_REQUEST: Rule(Access.ADMIN_THREAD),
    BridgeMethod.THREAD_IMAGES_READ: Rule(Access.OWN_THREAD),
    BridgeMethod.THREAD_READ_STATE_UPDATE: Rule(Access.OWN_THREAD),
}
_ADMIN_RULE = Rule(Access.ADMIN)


def rule_for(method: BridgeMethod) -> Rule:
    return _THREAD_RULES.get(method, _ADMIN_RULE)
