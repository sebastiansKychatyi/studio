API_PREFIX = "/api/team"

API_KEY_PREFIX = "duo_"
API_KEY_SCOPE_JOBS = "jobs"
API_KEY_SCOPE_FULL = "full"
API_KEY_SCOPE_CODE = "code"  # Claude Code ⇄ Telegram bridge only (code_bridge.py)
API_KEY_SCOPES = (API_KEY_SCOPE_JOBS, API_KEY_SCOPE_FULL, API_KEY_SCOPE_CODE)
API_KEYS_PER_USER = 20
JOBS_PATH = f"{API_PREFIX}/jobs"
CODE_PATH = f"{API_PREFIX}/code"

JOB_STATUS_FOUND = "found"
JOB_STATUS_APPLIED = "applied"
JOB_STATUS_INTERVIEW = "interview"
JOB_STATUS_OFFER = "offer"
JOB_STATUS_REJECTED = "rejected"
JOB_STATUSES = (JOB_STATUS_FOUND, JOB_STATUS_APPLIED, JOB_STATUS_INTERVIEW, JOB_STATUS_OFFER, JOB_STATUS_REJECTED)

WORK_FORMATS = ("remote", "hybrid", "office")
SALARY_PERIOD_MONTH = "month"
SALARY_PERIODS = ("hour", SALARY_PERIOD_MONTH, "year")

JOB_STATUSES_AFTER_INTERVIEW = (JOB_STATUS_INTERVIEW, JOB_STATUS_OFFER)

CV_MAX_BYTES = 5 * 1024 * 1024
CV_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".odt": "application/vnd.oasis.opendocument.text",
}
CVS_PER_USER = 30

JOB_VIA_PANEL = "panel"
JOB_VIA_CLAUDE = "claude"

WORK_CODE_IN = "in"
WORK_CODE_OUT = "out"
WORK_CODE_KINDS = (WORK_CODE_IN, WORK_CODE_OUT)
WORK_CODE_TOKEN_BYTES = 24

WORK_SCAN_IN = "in"
WORK_SCAN_OUT = "out"
WORK_SCAN_ALREADY_IN = "already_in"
WORK_SCAN_NOT_IN = "not_in"

WORK_RANGE_MAX_DAYS = 62
WORK_NOTE_MAX = 300
