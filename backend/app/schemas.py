import datetime as dt
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

Title = Field(min_length=1, max_length=120)


class Orm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# Auth / users
class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)


class UserOut(Orm):
    id: int
    username: str
    name: str


class MeOut(BaseModel):
    user: UserOut | None


# Kanban
class CardIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field("", max_length=10000)
    assignee_id: int | None = None
    due_date: date | None = None
    is_private: bool = False
    client_id: int | None = None
    project_id: int | None = None


class CardPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    description: str | None = Field(None, max_length=10000)
    assignee_id: int | None = None
    column_id: int | None = None
    position: int | None = Field(None, ge=0)
    due_date: date | None = None
    is_private: bool | None = None
    client_id: int | None = None
    project_id: int | None = None


class CardOut(Orm):
    id: int
    column_id: int
    title: str
    description: str
    assignee_id: int | None
    created_by: int | None
    position: int
    due_date: date | None
    is_private: bool
    updated_at: datetime
    client_id: int | None = None
    project_id: int | None = None


class MentionOut(CardOut):
    board_id: int
    board_title: str
    column_title: str


class ColumnIn(BaseModel):
    title: str = Title


class ColumnPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=120)
    position: int | None = Field(None, ge=0)


class ColumnOut(Orm):
    id: int
    title: str
    position: int
    cards: list[CardOut] = []


class BoardIn(BaseModel):
    title: str = Title
    columns: list[str] = Field(default_factory=list, max_length=12)
    member_ids: list[int] = Field(default_factory=list, max_length=50)


class BoardPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=120)
    position: int | None = Field(None, ge=0)


class MembersIn(BaseModel):
    user_ids: list[int] = Field(default_factory=list, max_length=50)


class BoardOut(Orm):
    id: int
    title: str
    created_by: int | None
    member_ids: list[int]

    @computed_field
    @property
    def is_private(self) -> bool:
        """Shared with nobody."""
        return not self.member_ids


class ColumnRef(Orm):
    id: int
    title: str


class BoardListItem(BoardOut):
    columns: list[ColumnRef]


class BoardFull(BoardOut):
    columns: list[ColumnOut]


# Alarms
TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"


def _check_days(v: list[int] | None) -> list[int] | None:
    if v is not None and any(d < 0 or d > 6 for d in v):
        raise ValueError("days must be 0..6")
    return sorted(set(v)) if v is not None else None


class AlarmIn(BaseModel):
    time: str = Field(pattern=TIME_PATTERN)
    label: str = Field("", max_length=120)
    days: list[int] = Field(default_factory=list, max_length=7)
    enabled: bool = True

    _days = field_validator("days")(_check_days)


class AlarmPatch(BaseModel):
    time: str | None = Field(None, pattern=TIME_PATTERN)
    label: str | None = Field(None, max_length=120)
    days: list[int] | None = Field(None, max_length=7)
    enabled: bool | None = None

    _days = field_validator("days")(_check_days)


class AlarmOut(BaseModel):
    id: int
    time: str
    label: str
    days: list[int]
    enabled: bool
    updated_at: datetime | None = None


# Expenses / income: entered in EUR/UAH/USD, stored in EUR
ExpenseCategory = Literal["food", "transport", "home", "software", "tech", "fun", "health", "other"]
IncomeCategory = Literal["projects", "salary", "support", "sale", "gift", "refund", "other"]
Currency = Literal["EUR", "UAH", "USD"]
Amount = Field(gt=0, le=Decimal("100000000"), decimal_places=2)


# Built-in key or "c<id>" of a custom category; checked in the router
CategoryKey = Field("other", min_length=1, max_length=20)


class ExpenseIn(BaseModel):
    amount: Decimal = Amount
    currency: Currency = "EUR"
    category: str = CategoryKey
    note: str = Field("", max_length=200)
    spent_on: date
    client_id: int | None = None
    project_id: int | None = None


class ExpensePatch(BaseModel):
    amount: Decimal | None = Field(None, gt=0, le=Decimal("100000000"), decimal_places=2)
    currency: Currency | None = None
    category: str | None = Field(None, min_length=1, max_length=20)
    note: str | None = Field(None, max_length=200)
    spent_on: date | None = None
    client_id: int | None = None
    project_id: int | None = None


class IncomeIn(ExpenseIn):
    pass


class IncomePatch(ExpensePatch):
    pass


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    icon: str = Field("tag", pattern=r"^[a-z]{1,20}$")
    color: str = Field("#9CA3AF", pattern=r"^#[0-9A-Fa-f]{6}$")


class CategoryPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=40)
    icon: str | None = Field(None, pattern=r"^[a-z]{1,20}$")
    color: str | None = Field(None, pattern=r"^#[0-9A-Fa-f]{6}$")


class CategoryOut(Orm):
    id: int
    name: str
    icon: str
    color: str

    @computed_field
    @property
    def key(self) -> str:
        return f"c{self.id}"


class MoneyOut(Orm):
    id: int
    amount: float  # EUR
    original_amount: float
    currency: str
    rate: float
    category: str
    note: str
    spent_on: date
    recurring_id: int | None = None
    updated_at: datetime | None = None
    client_id: int | None = None
    project_id: int | None = None


# Monthly templates (category is checked against the kind in the router)
class RecurringIn(BaseModel):
    title: str = Title
    category: str = Field("other", max_length=20)
    amount: Decimal | None = Field(None, gt=0, le=Decimal("100000000"), decimal_places=2)
    currency: Currency = "EUR"
    day: int = Field(1, ge=1, le=31)


class RecurringPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=120)
    category: str | None = Field(None, max_length=20)
    amount: Decimal | None = Field(None, gt=0, le=Decimal("100000000"), decimal_places=2)
    currency: Currency | None = None
    day: int | None = Field(None, ge=1, le=31)


class RecurringOut(Orm):
    id: int
    title: str
    category: str
    amount: float | None
    currency: str
    day: int
    entry: MoneyOut | None = None  # this month's payment, if done
    last_amount: float | None = None  # last paid amount (in last_currency), hint for variable amounts
    last_currency: str | None = None


class PayIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    amount: Decimal | None = Field(None, gt=0, le=Decimal("100000000"), decimal_places=2)
    currency: Currency | None = None
    spent_on: date | None = None


class MonthTotal(BaseModel):
    month: str  # YYYY-MM
    total: float


# Calendar
class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    date: dt.date
    start: str = Field(pattern=TIME_PATTERN)
    end: str = Field(pattern=TIME_PATTERN)
    repeat: Literal["none", "weekly"] = "none"
    days: list[int] = Field(default_factory=list, max_length=7)
    until: dt.date | None = None
    color: str = Field("#5B4BFF", pattern=r"^#[0-9A-Fa-f]{6}$")
    note: str = Field("", max_length=5000)
    remind: int | None = Field(None, ge=0, le=10080)  # minutes before, up to a week
    client_id: int | None = None

    _days = field_validator("days")(_check_days)


class EventPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    date: dt.date | None = None
    start: str | None = Field(None, pattern=TIME_PATTERN)
    end: str | None = Field(None, pattern=TIME_PATTERN)
    repeat: Literal["none", "weekly"] | None = None
    days: list[int] | None = Field(None, max_length=7)
    until: dt.date | None = None
    color: str | None = Field(None, pattern=r"^#[0-9A-Fa-f]{6}$")
    note: str | None = Field(None, max_length=5000)
    remind: int | None = Field(None, ge=0, le=10080)
    client_id: int | None = None

    _days = field_validator("days")(_check_days)


class EventOut(BaseModel):
    id: int
    title: str
    date: dt.date
    start: str
    end: str
    repeat: str
    days: list[int]
    until: dt.date | None
    skip: list[dt.date]
    color: str
    note: str
    remind: int | None
    updated_at: datetime | None = None
    client_id: int | None = None


class SkipIn(BaseModel):
    date: date


class DueCard(BaseModel):
    id: int
    title: str
    due_date: date
    board_id: int
    board_title: str
    column_title: str
    done: bool  # in the last column


# Calendar access
class CalendarAccessOut(BaseModel):
    shared_with: list[int]  # who can see my calendar
    shared_to_me: list[UserOut]  # whose calendars I can see
    enabled: bool = True  # sharing switched on (CALENDAR_SHARING)


class SettingsIn(BaseModel):
    data: dict = Field(default_factory=dict)


# Web Push
class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=200)
    auth: str = Field(min_length=1, max_length=100)


class SubscriptionIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000, pattern=r"^https://")
    keys: PushKeys


class UnsubscribeIn(BaseModel):
    endpoint: str = Field(max_length=2000)


class PushKeyOut(BaseModel):
    key: str  # VAPID public key (applicationServerKey)
    enabled: bool


class SnoozeIn(BaseModel):
    alarm_id: int
    time: str = Field(pattern=TIME_PATTERN)
    label: str = Field("", max_length=120)
    minutes: int = Field(10, ge=1, le=60)
    tag: str | None = Field(None, pattern=r"^[a-z0-9-]{1,60}$")  # notification tag of the app's own snooze


class SnoozeCancelIn(BaseModel):
    tag: str = Field(pattern=r"^[a-z0-9-]{1,60}$")


# "Today" screen (GET /today) and the morning summary
class TodayAlarm(BaseModel):
    id: int
    time: str
    label: str
    at: datetime  # next ring, user's time zone


class TodayEvent(BaseModel):
    id: int
    title: str
    start: str
    end: str
    color: str
    repeat: str
    note: str


class TodayCard(BaseModel):
    id: int
    title: str
    due_date: date | None
    assignee_id: int | None
    board_id: int
    board_title: str
    column_title: str
    done_column_id: int  # last column of the board = done


class TodayTasks(BaseModel):
    overdue: list[TodayCard] = []
    today: list[TodayCard] = []
    assigned: list[TodayCard] = []  # mine, no deadline due yet


class TodayBill(BaseModel):
    id: int
    title: str
    category: str
    amount: float | None
    currency: str
    day: int
    overdue: bool


class TodayMoney(BaseModel):
    month: str  # YYYY-MM
    spent_today: float  # EUR
    spent_month: float  # EUR
    bills: list[TodayBill] = []


class TodayClass(BaseModel):
    lesson_id: int
    subject_id: int
    subject: str
    color: str
    start: str
    end: str
    kind: str
    room: str


class TodayWork(BaseModel):
    id: int
    title: str
    kind: str
    subject: str | None
    color: str | None
    due: date
    due_time: str | None
    status: str


class TodayOut(BaseModel):
    date: date
    now: datetime
    tz: str
    next_alarm: TodayAlarm | None
    events: list[TodayEvent]
    tasks: TodayTasks
    money: TodayMoney
    classes: list[TodayClass] = []
    study: list[TodayWork] = []  # not done, due within a week or overdue
    followups: list["TodayFollowup"] = []  # "contact again" due by this day
    waiting: list["TodayInvoice"] = []  # unpaid invoices (overdue first)


class TodayFollowup(BaseModel):
    id: int
    client_id: int
    client: str
    text: str
    followup: date


class TodayInvoice(BaseModel):
    id: int
    client_id: int
    client: str
    title: str
    number: str
    amount: float
    currency: str
    due: date
    overdue: bool


# Study: semester, subjects with weekly classes, assignments / exams
StudyKind = Literal["assignment", "project", "exam", "credit"]
LessonKind = Literal["lecture", "seminar", "lab"]
Color = Field("#5B4BFF", pattern=r"^#[0-9A-Fa-f]{6}$")


class BreakRange(BaseModel):
    start: date = Field(alias="from")
    end: date = Field(alias="to")
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)


class SemesterIn(BaseModel):
    title: str = Title
    start: date
    end: date
    breaks: list[BreakRange] = Field(default_factory=list, max_length=60)
    remind: int | None = Field(None, ge=0, le=240)  # minutes before a class


class SemesterOut(BaseModel):
    id: int
    title: str
    start: date
    end: date
    breaks: list[BreakRange]
    remind: int | None


class StudyLink(BaseModel):
    title: str = Field("", max_length=60)
    url: str = Field(max_length=500, pattern=r"^https?://")


class SubjectIn(BaseModel):
    name: str = Title
    teacher: str = Field("", max_length=120)
    room: str = Field("", max_length=60)
    color: str = Color
    links: list[StudyLink] = Field(default_factory=list, max_length=10)
    note: str = Field("", max_length=5000)


class SubjectPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    teacher: str | None = Field(None, max_length=120)
    room: str | None = Field(None, max_length=60)
    color: str | None = Field(None, pattern=r"^#[0-9A-Fa-f]{6}$")
    links: list[StudyLink] | None = Field(None, max_length=10)
    note: str | None = Field(None, max_length=5000)


class LessonIn(BaseModel):
    subject_id: int
    weekday: int = Field(ge=0, le=6)
    start: str = Field(pattern=TIME_PATTERN)
    end: str = Field(pattern=TIME_PATTERN)
    kind: LessonKind = "lecture"
    room: str = Field("", max_length=60)


class LessonOut(LessonIn):
    id: int


class LessonsIn(BaseModel):
    lessons: list[LessonIn] = Field(max_length=200)


class SubjectOut(BaseModel):
    id: int
    name: str
    teacher: str
    room: str
    color: str
    links: list[StudyLink]
    note: str
    lessons: list[LessonOut]


class WorkIn(BaseModel):
    subject_id: int | None = None
    kind: StudyKind = "assignment"
    title: str = Field(min_length=1, max_length=200)
    due: date
    due_time: str | None = Field(None, pattern=TIME_PATTERN)
    status: Literal["todo", "doing", "done"] = "todo"
    grade: str = Field("", max_length=20)
    note: str = Field("", max_length=5000)


class WorkPatch(BaseModel):
    subject_id: int | None = None
    kind: StudyKind | None = None
    title: str | None = Field(None, min_length=1, max_length=200)
    due: date | None = None
    due_time: str | None = Field(None, pattern=TIME_PATTERN)
    status: Literal["todo", "doing", "done"] | None = None
    grade: str | None = Field(None, max_length=20)
    note: str | None = Field(None, max_length=5000)


class WorkOut(Orm):
    id: int
    subject_id: int | None
    kind: str
    title: str
    due: date
    due_time: str | None
    status: str
    grade: str
    note: str
    updated_at: datetime | None = None


class StudyOut(BaseModel):
    semester: SemesterOut | None
    subjects: list[SubjectOut]
    works: list[WorkOut]


# ===== CRM =====
ClientStatus = Literal["lead", "active", "paused", "former"]
Money = Field(None, ge=0, le=Decimal("100000000"), decimal_places=2)


class ClientIn(BaseModel):
    name: str = Title
    company: str = Field("", max_length=120)
    email: str = Field("", max_length=200)
    phone: str = Field("", max_length=60)
    telegram: str = Field("", max_length=60)
    website: str = Field("", max_length=200)
    lang: str = Field("", max_length=5)
    currency: str = Field("EUR", pattern=r"^[A-Z]{3}$")
    rate: Decimal | None = Money
    tags: list[str] = Field(default_factory=list, max_length=20)
    note: str = Field("", max_length=10000)
    status: ClientStatus = "active"


class ClientPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    company: str | None = Field(None, max_length=120)
    email: str | None = Field(None, max_length=200)
    phone: str | None = Field(None, max_length=60)
    telegram: str | None = Field(None, max_length=60)
    website: str | None = Field(None, max_length=200)
    lang: str | None = Field(None, max_length=5)
    currency: str | None = Field(None, pattern=r"^[A-Z]{3}$")
    rate: Decimal | None = Money
    tags: list[str] | None = Field(None, max_length=20)
    note: str | None = Field(None, max_length=10000)
    status: ClientStatus | None = None


class ClientOut(Orm):
    id: int
    name: str
    company: str
    email: str
    phone: str
    telegram: str
    website: str
    lang: str
    currency: str
    rate: float | None
    tags: list[str] | str
    note: str
    status: str


class ClientListItem(ClientOut):
    open_invoices: int = 0
    late_invoices: int = 0


class ProjectIn(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    status: Literal["active", "paused", "done"] = "active"
    budget: Decimal | None = Money
    rate: Decimal | None = Money
    start: date | None = None
    end: date | None = None


class ProjectPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=160)
    status: Literal["active", "paused", "done"] | None = None
    budget: Decimal | None = Money
    rate: Decimal | None = Money
    start: date | None = None
    end: date | None = None


class ProjectOut(Orm):
    id: int
    client_id: int
    title: str
    status: str
    budget: float | None
    rate: float | None
    start: date | None
    end: date | None


class ClientLogIn(BaseModel):
    kind: Literal["call", "email", "meeting", "message"] = "message"
    day: date
    text: str = Field("", max_length=10000)
    followup: date | None = None


class ClientLogPatch(BaseModel):
    text: str | None = Field(None, max_length=10000)
    followup: date | None = None
    followup_done: bool | None = None


class ClientLogOut(Orm):
    id: int
    client_id: int
    kind: str
    day: date
    text: str
    followup: date | None
    followup_done: bool


class InvoiceItem(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    hours: float | None = Field(None, ge=0, le=10000)
    rate: float | None = Field(None, ge=0)
    amount: float = Field(ge=0)


class InvoiceIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    project_id: int | None = None
    number: str = Field("", max_length=40)
    amount: Decimal | None = Money  # None = sum of items
    currency: str | None = Field(None, pattern=r"^[A-Z]{3}$")
    issued: date | None = None
    due: date | None = None  # None = issued + due days from the invoice settings
    items: list[InvoiceItem] = Field(default_factory=list, max_length=100)
    note: str = Field("", max_length=2000)


class InvoicePatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    number: str | None = Field(None, max_length=40)
    amount: Decimal | None = Money
    due: date | None = None
    note: str | None = Field(None, max_length=2000)


class PayInvoiceIn(BaseModel):
    paid_on: date | None = None


class InvoiceOut(Orm):
    id: int
    client_id: int
    project_id: int | None
    number: str
    title: str
    amount: float
    currency: str
    issued: date
    due: date
    paid_on: date | None
    income_id: int | None
    items: list[InvoiceItem] | str
    note: str
    status: str = "pending"  # pending | overdue | paid


class OpenCard(BaseModel):
    id: int
    title: str
    due_date: date | None
    board_id: int
    board_title: str
    column_title: str


class MeetingOut(BaseModel):
    id: int
    title: str
    date: date
    start: str
    end: str


class ClientDetail(BaseModel):
    client: ClientOut
    projects: list[ProjectOut]
    log: list[ClientLogOut]
    invoices: list[InvoiceOut]
    cards: list[OpenCard]
    meetings: list[MeetingOut]
    earned_total: float  # EUR
    earned_month: float
    minutes_total: int
    minutes_month: int


# ===== Time tracking =====
class TimeStartIn(BaseModel):
    client_id: int | None = None
    project_id: int | None = None
    card_id: int | None = None
    note: str = Field("", max_length=300)
    start: datetime | None = None  # offline start: the moment it was pressed


class TimeStopIn(BaseModel):
    end: datetime | None = None


class TimeIn(BaseModel):
    client_id: int | None = None
    project_id: int | None = None
    card_id: int | None = None
    note: str = Field("", max_length=300)
    start: datetime
    end: datetime


class TimePatch(BaseModel):
    client_id: int | None = None
    project_id: int | None = None
    card_id: int | None = None
    note: str | None = Field(None, max_length=300)
    start: datetime | None = None
    end: datetime | None = None


class TimeOut(Orm):
    id: int
    client_id: int | None
    project_id: int | None
    card_id: int | None
    note: str
    start: datetime
    end: datetime | None
    invoice_id: int | None
    updated_at: datetime | None = None

    # Always with a time zone (SQLite returns naive UTC values)
    @field_validator("start", "end", "updated_at")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return v.replace(tzinfo=dt.timezone.utc) if v is not None and v.tzinfo is None else v


class ReportRow(BaseModel):
    client_id: int | None
    project_id: int | None
    card_id: int | None
    title: str  # card title or note
    minutes: int
    rate: float | None
    amount: float | None
    currency: str


class TimeReport(BaseModel):
    rows: list[ReportRow]
    minutes: int
    amounts: dict[str, float]  # per currency
    unbilled_minutes: int


class TimeInvoiceIn(BaseModel):
    client_id: int
    project_id: int | None = None
    start: date = Field(alias="from")
    end: date = Field(alias="to")
    title: str = Field("", max_length=200)
    model_config = ConfigDict(populate_by_name=True)


# ===== Project monitoring =====
def _as_utc(v: datetime | None) -> datetime | None:
    # SQLite returns naive UTC values
    return v.replace(tzinfo=dt.timezone.utc) if v is not None and v.tzinfo is None else v


class MonitorProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field("", max_length=2000)
    enabled: bool = True


class MonitorProjectPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=80)
    description: str | None = Field(None, max_length=2000)
    enabled: bool | None = None


class MonitorEnvIn(BaseModel):
    project_id: int
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["production", "test"] = "production"
    base_url: str = Field(max_length=300, pattern=r"^https?://")
    api_token: str = Field("", max_length=300)  # empty = the environment stays disabled
    webhook_secret: str = Field("", max_length=300)
    enabled: bool = True
    poll_interval_seconds: int = Field(60, ge=15, le=3600)


class MonitorEnvPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=80)
    kind: Literal["production", "test"] | None = None
    base_url: str | None = Field(None, max_length=300, pattern=r"^https?://")
    api_token: str | None = Field(None, max_length=300)  # empty / missing = keep the saved one
    webhook_secret: str | None = Field(None, max_length=300)  # "" with clear_webhook = remove
    clear_webhook: bool = False
    enabled: bool | None = None
    poll_interval_seconds: int | None = Field(None, ge=15, le=3600)


class MonitorEnvOut(BaseModel):
    """Never contains the token or the secret, only whether they are set."""

    id: int
    project_id: int
    name: str
    kind: str
    base_url: str
    enabled: bool
    poll_interval_seconds: int
    has_token: bool
    has_webhook: bool
    state: str
    status: str
    fail_count: int
    last_poll_at: datetime | None
    last_ok_at: datetime | None
    last_error: str
    down_since: datetime | None
    degraded_since: datetime | None
    token_invalid: bool
    snapshot: dict | None  # last /status answer

    _utc = field_validator("last_poll_at", "last_ok_at", "down_since", "degraded_since")(_as_utc)


class MonitorProjectOut(BaseModel):
    id: int
    name: str
    description: str
    enabled: bool
    envs: list[MonitorEnvOut]


class MonitorEventOut(Orm):
    id: int
    at: datetime
    kind: str
    text: str

    _utc = field_validator("at")(_as_utc)


class MonitorErrorOut(Orm):
    id: int
    env_id: int
    remote_id: int
    source: str
    level: str
    logger_name: str
    message: str
    traceback: str
    path: str
    method: str
    user_id: int | None
    count: int
    first_seen_at: datetime | None
    last_seen_at: datetime | None
    resolved: bool
    mailed_at: datetime | None
    via: str

    _utc = field_validator("first_seen_at", "last_seen_at", "mailed_at")(_as_utc)


class MonitorSettingsIn(BaseModel):
    recipients: str = Field("", max_length=2000)  # comma separated; empty = MONITORING_ALERT_EMAILS


class MonitorSettingsOut(BaseModel):
    recipients: str
    default_recipients: str
    smtp: bool  # SMTP configured
    encrypted: bool  # MONITORING_SECRET_KEY set
    errors_interval: int


# ===== Assistant (panel chat + Telegram) =====
class AssistantIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class AssistantActionIn(BaseModel):
    accept: bool = True  # false = decline a proposed change


class AssistantMessageOut(BaseModel):
    id: int
    at: datetime
    role: str
    via: str
    engine: str
    text: str
    actions: list[dict]

    _utc = field_validator("at")(_as_utc)


class AssistantActionOut(BaseModel):
    message: AssistantMessageOut | None
    result: str


class AssistantStatus(BaseModel):
    telegram: bool  # bot configured on the server
    telegram_linked: bool
    bot: str | None  # bot username
    parser: bool  # Node + quick parser available
    claude: bool  # Claude CLI with a login for this user
    claude_source: str | None = None  # own (connected in Settings) | server (login made on the server) | None
    claude_hint: str = ""  # last characters of the own token
    model: str  # assistant default
    chat_model: str  # regular chat default
    models: list[str]
    sandbox: bool  # regular chats may write and run code (in the user's container)


ModelName = Literal["", "haiku", "sonnet", "opus"]  # "" = server default


class ChatIn(BaseModel):
    title: str = Field("", max_length=120)
    model: ModelName = ""


class ChatPatch(BaseModel):
    title: str | None = Field(None, max_length=120)
    model: ModelName | None = None


class ChatOut(BaseModel):
    id: int
    kind: str  # assistant | chat
    title: str
    model: str  # what is used (the chat's own or the default)
    own_model: str  # "" = default
    busy: bool  # an answer is being written
    updated_at: datetime

    _utc = field_validator("updated_at")(_as_utc)


class ChatMessagesOut(BaseModel):
    busy: bool
    messages: list[AssistantMessageOut]


class AssistantSendOut(BaseModel):
    question: AssistantMessageOut
    answer: AssistantMessageOut | None  # None = still working; poll the messages


class ClaudeLoginIn(BaseModel):
    # `claude setup-token` (sk-ant-oat…) or an Anthropic API key (sk-ant-api…)
    token: str = Field(min_length=20, max_length=500)


JobStatus = Literal["found", "applied", "interview", "offer", "rejected"]
WorkFormat = Literal["", "remote", "hybrid", "office"]
SalaryPeriod = Literal["hour", "month", "year"]
JobVia = Literal["panel", "claude"]
ApiKeyScope = Literal["jobs", "full", "code"]
CurrencyCode = Field("EUR", pattern=r"^[A-Z]{3}$")


class JobIn(BaseModel):
    position: str = Field(min_length=1, max_length=160)
    company: str = Field(min_length=1, max_length=160)
    url: str = Field("", max_length=500)
    location: str = Field("", max_length=120)
    work_format: WorkFormat = ""
    salary_min: Decimal | None = Money
    salary_max: Decimal | None = Money
    currency: str = CurrencyCode
    salary_period: SalaryPeriod = "month"
    source: str = Field("", max_length=60)
    status: JobStatus = "applied"
    applied_on: date | None = None
    cv_id: int | None = None
    contact: str = Field("", max_length=200)
    note: str = Field("", max_length=10000)
    via: JobVia = "panel"
    allow_duplicate: bool = False


class JobPatch(BaseModel):
    position: str | None = Field(None, min_length=1, max_length=160)
    company: str | None = Field(None, min_length=1, max_length=160)
    url: str | None = Field(None, max_length=500)
    location: str | None = Field(None, max_length=120)
    work_format: WorkFormat | None = None
    salary_min: Decimal | None = Money
    salary_max: Decimal | None = Money
    currency: str | None = Field(None, pattern=r"^[A-Z]{3}$")
    salary_period: SalaryPeriod | None = None
    source: str | None = Field(None, max_length=60)
    status: JobStatus | None = None
    applied_on: date | None = None
    cv_id: int | None = None
    contact: str | None = Field(None, max_length=200)
    note: str | None = Field(None, max_length=10000)


class JobOut(Orm):
    id: int
    position: str
    company: str
    url: str
    location: str
    work_format: str
    salary_min: float | None
    salary_max: float | None
    currency: str
    salary_period: str
    source: str
    status: str
    applied_on: date | None
    cv_id: int | None
    got_interview: bool
    contact: str
    note: str
    via: str
    added_by: int | None = None  # a helper who added it; empty = the owner
    created_at: datetime
    updated_at: datetime

    _utc = field_validator("created_at", "updated_at")(_as_utc)


class JobCheckOut(BaseModel):
    matches: list[JobOut]


class CvPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=80)
    note: str | None = Field(None, max_length=2000)


ShareLevel = Literal["none", "view", "edit"]  # edit = helps: adds and changes applications


class JobShareOut(BaseModel):
    id: int
    username: str
    name: str
    mine: ShareLevel  # what they may do with my job search
    theirs: ShareLevel  # what I may do with theirs


class JobShareIn(BaseModel):
    edit: bool = False


class CvOut(Orm):
    id: int
    name: str
    filename: str
    size: int
    note: str
    created_at: datetime
    sent: int = 0
    interviews: int = 0
    offers: int = 0
    rejected: int = 0

    _utc = field_validator("created_at")(_as_utc)


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scope: ApiKeyScope = "jobs"


class ApiKeyOut(Orm):
    id: int
    name: str
    scope: str
    hint: str
    created_at: datetime
    last_used_at: datetime | None

    _utc = field_validator("created_at", "last_used_at")(_as_utc)


class ApiKeyCreatedOut(ApiKeyOut):
    token: str


# Forward references (TodayOut lists types defined after it)
TodayOut.model_rebuild()


WorkScanResult = Literal["in", "out", "already_in", "not_in"]
WorkNote = Field("", max_length=300)


class WorkCodesOut(BaseModel):
    code_in: str
    code_out: str


class WorkScanIn(BaseModel):
    token: str = Field(min_length=8, max_length=64)


class WorkShiftOut(Orm):
    id: int
    user_id: int
    start: datetime
    end: datetime | None
    edited: bool
    note: str

    _utc = field_validator("start", "end")(_as_utc)


class WorkScanOut(BaseModel):
    result: WorkScanResult
    shift: WorkShiftOut | None


class WorkShiftsOut(BaseModel):
    shifts: list[WorkShiftOut]
    open: list[WorkShiftOut]


class WorkShiftIn(BaseModel):
    start: datetime
    end: datetime
    note: str = WorkNote


class WorkShiftPatch(BaseModel):
    start: datetime | None = None
    end: datetime | None = None
    note: str | None = Field(None, max_length=300)
