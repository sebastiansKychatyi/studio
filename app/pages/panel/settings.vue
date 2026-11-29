<script setup lang="ts">
// Account settings: appearance (stored on the server), who sees my calendar, who has access to my boards.
import { API_KEY_SCOPES, CURRENCIES, type ApiKeyScope, type Currency, type TeamApiKey, type TeamBoardItem, type TeamUser } from '~/composables/useTeam'

const { t } = useSite()
const localePath = useLocalePath()
const { api, user, users } = useTeam()
const { pref } = usePrefs()

const p = computed(() => t.value.panel)
const st = computed(() => t.value.panel.settings)

const theme = pref<'light' | 'dark' | 'system'>('theme', 'system')
const layout = pref<'grid' | 'row'>('kanbanLayout', 'grid')
const calendarView = pref<'week' | 'month'>('calendarView', 'week')
const currency = pref<Currency>('currency', 'EUR')
const openBoards = pref<number[]>('kanbanBoards', [])
const SYMBOLS: Record<Currency, string> = { EUR: '€', UAH: '₴', USD: '$' }

const others = computed(() => users.value.filter((u) => u.id !== user.value?.id))
const initial = (u?: TeamUser) => (u?.name || u?.username || '?').charAt(0).toUpperCase()
const nameOf = (id: number | null) => users.value.find((u) => u.id === id)

// Calendar access
const sharedWith = ref<number[]>([])
const sharedToMe = ref<TeamUser[]>([])
const calShared = ref(true) // sharing switched on on the server
const boards = ref<TeamBoardItem[]>([])
const loading = ref(true)
const saved = ref(false)
const failed = ref(false)

function flash(ok: boolean) {
  const r = ok ? saved : failed
  r.value = true
  setTimeout(() => (r.value = false), 2000)
}

onMounted(async () => {
  try {
    const [access, list] = await Promise.all([
      api<{ shared_with: number[]; shared_to_me: TeamUser[]; enabled?: boolean }>('/calendar/access'),
      api<TeamBoardItem[]>('/boards'),
    ])
    sharedWith.value = access.shared_with
    sharedToMe.value = access.shared_to_me
    calShared.value = access.enabled !== false
    boards.value = list
  } catch (err) {
    if (httpStatus(err) === 401) navigateTo(localePath('/login'))
    else flash(false)
  } finally {
    loading.value = false
  }
})

async function toggleCalendar(uid: number) {
  const ids = sharedWith.value.includes(uid) ? sharedWith.value.filter((x) => x !== uid) : [...sharedWith.value, uid]
  sharedWith.value = ids
  try {
    await api('/calendar/access', { method: 'PUT', body: { user_ids: ids } })
    flash(true)
  } catch {
    flash(false)
  }
}

// Installed app
const { canInstall, standalone, ios, updateReady, install, update } = usePwa()
const version = useRuntimeConfig().public.appVersion

// Notifications: this device's subscription + account-wide types and quiet hours (read by the server)
const { permission, subscribed, serverReady, check, enable, disable, test } = usePush()
const KINDS = ['alarms', 'events', 'classes', 'study', 'due', 'mentions', 'assign', 'bills', 'clients', 'invoices', 'timer', 'jobs'] as const
// Invoice details (seller), used on the printable invoice; Slovak fields, all optional
const INVOICE_FIELDS = ['name', 'address', 'ico', 'dic', 'icdph', 'register', 'iban', 'swift', 'bank', 'email', 'phone', 'note', 'prefix', 'dueDays'] as const
const invoice = pref<Record<string, string>>('invoice', {})
const setInvoice = (key: string, value: string) => (invoice.value = { ...invoice.value, [key]: value.trim() })
interface NotifyPrefs { quiet?: boolean; quietFrom?: string; quietTo?: string; summaryAt?: string; eveningAt?: string; [kind: string]: boolean | string | undefined }
// Daily summaries: morning on by default, evening ("what is tomorrow") off
const SUMMARIES = [
  { key: 'summary', at: 'summaryAt', def: '07:30', on: (n: NotifyPrefs) => n.summary !== false },
  { key: 'evening', at: 'eveningAt', def: '20:00', on: (n: NotifyPrefs) => n.evening === true },
] as const
const notify = pref<NotifyPrefs>('notify', {})
const setNotify = (patch: NotifyPrefs) => (notify.value = { ...notify.value, ...patch })
const pushBusy = ref(false)
const pushText = ref('')
onMounted(check)
async function togglePush() {
  pushBusy.value = true
  try {
    if (subscribed.value) await disable()
    else await enable()
  } catch {
    flash(false)
  } finally {
    pushBusy.value = false
  }
}
async function sendTest() {
  try {
    const { sent } = await test()
    pushText.value = sent ? `${st.value.notify.testSent}: ${sent}` : st.value.notify.testNone
  } catch {
    pushText.value = p.value.errorServer
  }
  setTimeout(() => (pushText.value = ''), 4000)
}

// Telegram: notifications to the own private chat + the assistant there
const tg = ref<{ telegram: boolean; telegram_linked: boolean; bot: string | null; claude: boolean; claude_source: 'own' | 'server' | null; claude_hint: string; model: string } | null>(null)
const tgBusy = ref(false)
const refreshTelegram = () => api<NonNullable<typeof tg.value>>('/assistant').then((s) => (tg.value = s)).catch(() => {})
onMounted(refreshTelegram)
async function connectTelegram() {
  // Opened before the request: phones block windows opened later, after an await
  const win = window.open('', '_blank')
  tgBusy.value = true
  try {
    const { url } = await api<{ url: string }>('/assistant/telegram', { method: 'POST' })
    if (win) win.location.href = url
    else location.href = url
  } catch {
    win?.close()
    flash(false)
  } finally {
    tgBusy.value = false
  }
}
// Back from Telegram after "Start": show the new state without a reload
const onVisible = () => document.visibilityState === 'visible' && tg.value && !tg.value.telegram_linked && refreshTelegram()
onMounted(() => document.addEventListener('visibilitychange', onVisible))
onBeforeUnmount(() => document.removeEventListener('visibilitychange', onVisible))
async function unlinkTelegram() {
  await api('/assistant/telegram', { method: 'DELETE' }).catch(() => flash(false))
  tg.value = tg.value && { ...tg.value, telegram_linked: false }
}

// Own Claude for the assistant: everyone decides for themselves (setup-token or API key, checked before saving)
const claudeToken = ref('')
const claudeBusy = ref(false)
const claudeError = ref('')
async function connectClaude() {
  claudeBusy.value = true
  claudeError.value = ''
  try {
    await api('/assistant/claude', { method: 'PUT', body: { token: claudeToken.value.trim() } })
    claudeToken.value = ''
    await refreshTelegram()
    flash(true)
  } catch (e: any) {
    claudeError.value = e?.data?.detail || st.value.claude.failed
  } finally {
    claudeBusy.value = false
  }
}
async function disconnectClaude() {
  await api('/assistant/claude', { method: 'DELETE' }).catch(() => flash(false))
  await refreshTelegram()
}

const apiKeys = ref<TeamApiKey[]>([])
const keyForm = reactive({ name: '', scope: 'jobs' as ApiKeyScope })
const newKey = ref<{ token: string; command: string; bridge: boolean } | null>(null)
const keyBusy = ref(false)
const revokeId = ref<number | null>(null)
const copiedText = ref('')
const COPIED_FOR_MS = 2000
const CONFIRM_FOR_MS = 3000
const loadApiKeys = () => api<TeamApiKey[]>('/api-keys').then((list) => (apiKeys.value = list)).catch(() => {})
onMounted(loadApiKeys)
const claudeMcpCommand = (token: string) => `claude mcp add --transport http duo-studio ${location.origin}/api/team/mcp --header "Authorization: Bearer ${token}"`
// Claude Code ⇄ Telegram bridge (public/claude/studio-cc.py); on Windows use python instead of python3
const bridgeCommand = (token: string) => `curl -fsSL ${location.origin}/claude/studio-cc.py -o studio-cc.py && python3 studio-cc.py install --url ${location.origin} --key ${token}`
async function createApiKey() {
  keyBusy.value = true
  try {
    const created = await api<TeamApiKey & { token: string }>('/api-keys', { method: 'POST', body: { name: keyForm.name.trim(), scope: keyForm.scope } })
    newKey.value = created.scope === 'code' ? { token: created.token, command: bridgeCommand(created.token), bridge: true } : { token: created.token, command: claudeMcpCommand(created.token), bridge: false }
    keyForm.name = ''
    await loadApiKeys()
  } catch {
    flash(false)
  } finally {
    keyBusy.value = false
  }
}
async function revokeApiKey(id: number) {
  if (revokeId.value !== id) {
    revokeId.value = id
    setTimeout(() => revokeId.value === id && (revokeId.value = null), CONFIRM_FOR_MS)
    return
  }
  revokeId.value = null
  await api(`/api-keys/${id}`, { method: 'DELETE' }).catch(() => flash(false))
  await loadApiKeys()
}
async function copyText(text: string) {
  await navigator.clipboard.writeText(text)
  copiedText.value = text
  setTimeout(() => copiedText.value === text && (copiedText.value = ''), COPIED_FOR_MS)
}
const fmtUsed = (iso: string) => new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

const myBoards = computed(() => boards.value.filter((b) => b.created_by === user.value?.id))
const sharedBoards = computed(() => boards.value.filter((b) => b.created_by !== user.value?.id))
function openBoard(id: number) {
  openBoards.value = [id]
  navigateTo(localePath('/panel'))
}
</script>

<template>
  <div class="st">
    <header class="tp-head">
      <div>
        <h1>{{ st.title }}</h1>
        <p>{{ st.subtitle }}</p>
      </div>
    </header>

    <div class="st-grid">
      <!-- Appearance -->
      <section class="st-card">
        <h2><AppIcon name="spark" /> {{ st.look }}</h2>
        <div class="st-row">
          <span>{{ st.theme }}</span>
          <div class="ex-seg" role="radiogroup" :aria-label="st.theme">
            <button v-for="v in (['light', 'dark', 'system'] as const)" :key="v" type="button" role="radio" :aria-checked="theme === v" :class="{ on: theme === v }" @click="theme = v">
              <AppIcon :name="v === 'light' ? 'sun' : v === 'dark' ? 'moon' : 'laptop'" />{{ st.themes[v] }}
            </button>
          </div>
        </div>
        <div class="st-row">
          <span>{{ st.kanban }}</span>
          <div class="ex-seg" role="radiogroup" :aria-label="st.kanban">
            <button type="button" role="radio" :aria-checked="layout === 'grid'" :class="{ on: layout === 'grid' }" @click="layout = 'grid'"><AppIcon name="grid" />{{ p.kanban.grid }}</button>
            <button type="button" role="radio" :aria-checked="layout === 'row'" :class="{ on: layout === 'row' }" @click="layout = 'row'"><AppIcon name="tasks" />{{ p.kanban.row }}</button>
          </div>
        </div>
        <div class="st-row">
          <span>{{ st.calendar }}</span>
          <div class="ex-seg" role="radiogroup" :aria-label="st.calendar">
            <button type="button" role="radio" :aria-checked="calendarView === 'week'" :class="{ on: calendarView === 'week' }" @click="calendarView = 'week'">{{ p.calendar.week }}</button>
            <button type="button" role="radio" :aria-checked="calendarView === 'month'" :class="{ on: calendarView === 'month' }" @click="calendarView = 'month'">{{ p.calendar.month }}</button>
          </div>
        </div>
        <div class="st-row">
          <span>{{ st.currency }}</span>
          <div class="ex-seg" role="radiogroup" :aria-label="st.currency">
            <button v-for="c in CURRENCIES" :key="c" type="button" role="radio" :aria-checked="currency === c" :class="{ on: currency === c }" @click="currency = c">{{ SYMBOLS[c] }} {{ c }}</button>
          </div>
        </div>
        <p class="st-note">{{ st.synced }}</p>
      </section>

      <!-- Installed app -->
      <section class="st-card">
        <h2><AppIcon name="phone" /> {{ p.app.title }}</h2>
        <div class="st-row">
          <span>{{ p.app.status }}</span>
          <b v-if="standalone" class="st-ok">✓ {{ p.app.installed }}</b>
          <button v-else-if="canInstall" type="button" class="btn btn-primary btn-sm" @click="install"><AppIcon name="download" /> {{ p.app.install }}</button>
          <span v-else class="st-muted">{{ p.app.notInstalled }}</span>
        </div>
        <p v-if="ios && !standalone" class="st-note">{{ p.app.iosHint }}</p>
        <p v-else-if="!standalone && !canInstall" class="st-note">{{ p.app.androidHint }}</p>
        <div class="st-row">
          <span>{{ p.app.version }}</span>
          <span class="st-version">{{ version }}</span>
        </div>
        <button v-if="updateReady" type="button" class="btn btn-ghost btn-sm st-update" @click="update"><AppIcon name="spark" /> {{ p.app.update }}</button>
      </section>

      <!-- Notifications -->
      <section class="st-card st-wide">
        <h2><AppIcon name="bell" /> {{ st.notify.title }}</h2>
        <div class="st-row">
          <span>{{ st.notify.device }}</span>
          <span v-if="permission === 'unsupported'" class="st-muted">{{ st.notify.unsupported }}</span>
          <span v-else-if="permission === 'denied'" class="st-muted">{{ st.notify.blocked }}</span>
          <button v-else type="button" class="btn btn-sm" :class="subscribed ? 'btn-ghost' : 'btn-primary'" :disabled="pushBusy" @click="togglePush">
            <AppIcon name="bell" /> {{ subscribed ? st.notify.disable : st.notify.enable }}
          </button>
        </div>
        <p v-if="!serverReady" class="st-note st-warn">{{ st.notify.serverOff }}</p>
        <div class="st-kinds">
          <label v-for="kind in KINDS" :key="kind" class="st-kind">
            <input type="checkbox" class="kb-check" :checked="notify[kind] !== false" @change="setNotify({ [kind]: ($event.target as HTMLInputElement).checked })">
            <span>{{ st.notify.kinds[kind] }}</span>
          </label>
        </div>
        <div class="st-row">
          <span>{{ st.notify.timerHours }}</span>
          <input type="number" class="tp-input st-at" min="1" max="24" :value="notify.timerHours || 4" :aria-label="st.notify.timerHours" @change="setNotify({ timerHours: ($event.target as HTMLInputElement).value })">
        </div>
        <div v-for="s in SUMMARIES" :key="s.key" class="st-row">
          <label class="st-kind">
            <input type="checkbox" class="kb-check" :checked="s.on(notify)" @change="setNotify({ [s.key]: ($event.target as HTMLInputElement).checked })">
            <span>{{ st.notify[s.key] }}</span>
          </label>
          <input type="time" class="tp-input st-at" :value="notify[s.at] || s.def" :disabled="!s.on(notify)" :aria-label="st.notify[s.key]" @change="setNotify({ [s.at]: ($event.target as HTMLInputElement).value })">
        </div>
        <div class="st-row">
          <label class="st-kind">
            <input type="checkbox" class="kb-check" :checked="!!notify.quiet" @change="setNotify({ quiet: ($event.target as HTMLInputElement).checked })">
            <span>{{ st.notify.quiet }}</span>
          </label>
          <span class="st-quiet">
            <input type="time" class="tp-input" :value="notify.quietFrom || '22:00'" :disabled="!notify.quiet" :aria-label="st.notify.quiet" @change="setNotify({ quietFrom: ($event.target as HTMLInputElement).value })">
            –
            <input type="time" class="tp-input" :value="notify.quietTo || '07:00'" :disabled="!notify.quiet" :aria-label="st.notify.quiet" @change="setNotify({ quietTo: ($event.target as HTMLInputElement).value })">
          </span>
        </div>
        <div class="st-row">
          <button type="button" class="btn btn-ghost btn-sm" :disabled="!subscribed && !tg?.telegram_linked" @click="sendTest"><AppIcon name="send" /> {{ st.notify.test }}</button>
          <span v-if="pushText" class="st-muted">{{ pushText }}</span>
        </div>
        <!-- Honest limits of web notifications -->
        <details class="st-limits">
          <summary>{{ st.notify.limitsTitle }}</summary>
          <p v-for="(line, i) in st.notify.limits" :key="i">{{ line }}</p>
        </details>
      </section>

      <!-- Telegram -->
      <section v-if="tg?.telegram" class="st-card">
        <h2><AppIcon name="telegram" /> {{ st.telegram.title }}</h2>
        <p class="st-note">{{ tg.telegram_linked ? st.telegram.linked : st.telegram.hint }}</p>
        <div class="st-row">
          <template v-if="tg.telegram_linked">
            <label class="st-kind">
              <input type="checkbox" class="kb-check" :checked="notify.telegram !== false" @change="setNotify({ telegram: ($event.target as HTMLInputElement).checked })">
              <span>{{ st.telegram.notify }}</span>
            </label>
            <button type="button" class="btn btn-ghost btn-sm" @click="unlinkTelegram">{{ st.telegram.unlink }}</button>
          </template>
          <template v-else>
            <button type="button" class="btn btn-primary btn-sm" :disabled="tgBusy" @click="connectTelegram"><AppIcon name="telegram" /> {{ st.telegram.connect }}</button>
            <button type="button" class="btn btn-ghost btn-sm" @click="refreshTelegram">{{ st.telegram.check }}</button>
          </template>
        </div>
        <p class="st-muted">{{ st.telegram.privacy }}</p>
      </section>

      <!-- Own Claude for the assistant -->
      <section v-if="tg" class="st-card">
        <h2><AppIcon name="bot" /> Claude</h2>
        <p class="st-note">
          <template v-if="tg.claude_source === 'own'">{{ st.claude.own }} (…{{ tg.claude_hint }}, {{ tg.model }})</template>
          <template v-else-if="tg.claude_source === 'server'">{{ st.claude.server }}</template>
          <template v-else>{{ st.claude.hint }}</template>
        </p>
        <form v-if="tg.claude_source !== 'own'" class="st-row" @submit.prevent="connectClaude">
          <input v-model="claudeToken" type="password" class="tp-input" autocomplete="off" spellcheck="false" placeholder="sk-ant-oat01-…" :aria-label="st.claude.token" required minlength="20">
          <button type="submit" class="btn btn-primary btn-sm" :disabled="claudeBusy || claudeToken.trim().length < 20">
            <span v-if="claudeBusy" class="spinner" /> {{ claudeBusy ? st.claude.checking : st.claude.connect }}
          </button>
        </form>
        <div v-else class="st-row">
          <button type="button" class="btn btn-ghost btn-sm" @click="disconnectClaude">{{ st.claude.disconnect }}</button>
        </div>
        <p v-if="claudeError" class="st-muted" role="alert">{{ claudeError }}</p>
        <details v-if="tg.claude_source !== 'own'" class="st-muted">
          <summary>{{ st.claude.how }}</summary>
          <ol>
            <li v-for="step in st.claude.steps" :key="step">{{ step }}</li>
          </ol>
        </details>
        <p class="st-muted">{{ st.claude.privacy }}</p>
      </section>

      <section id="api-keys" class="st-card st-wide">
        <h2><AppIcon name="plug" /> {{ st.apiKeys.title }}</h2>
        <p class="st-note">{{ st.apiKeys.hint }}</p>
        <form class="st-keyform" @submit.prevent="createApiKey">
          <input v-model="keyForm.name" class="tp-input" required maxlength="80" :placeholder="st.apiKeys.namePh" :aria-label="st.apiKeys.name">
          <select v-model="keyForm.scope" class="tp-input" :aria-label="st.apiKeys.scope">
            <option v-for="s in API_KEY_SCOPES" :key="s" :value="s">{{ st.apiKeys.scopes[s] }}</option>
          </select>
          <button type="submit" class="btn btn-primary btn-sm" :disabled="keyBusy || !keyForm.name.trim()">{{ st.apiKeys.create }}</button>
        </form>
        <div v-if="newKey" class="st-newkey" role="status">
          <b>{{ st.apiKeys.created }}</b>
          <div class="st-copyrow">
            <code>{{ newKey.token }}</code>
            <button type="button" class="btn btn-ghost btn-sm" @click="copyText(newKey.token)"><AppIcon :name="copiedText === newKey.token ? 'check' : 'copy'" /> {{ copiedText === newKey.token ? st.apiKeys.copied : st.apiKeys.copy }}</button>
          </div>
          <span>{{ newKey.bridge ? st.apiKeys.bridge : st.apiKeys.command }}</span>
          <div class="st-copyrow">
            <code>{{ newKey.command }}</code>
            <button type="button" class="btn btn-ghost btn-sm" @click="copyText(newKey.command)"><AppIcon :name="copiedText === newKey.command ? 'check' : 'copy'" /> {{ copiedText === newKey.command ? st.apiKeys.copied : st.apiKeys.copy }}</button>
          </div>
          <button type="button" class="btn btn-ghost btn-sm" @click="newKey = null">{{ st.apiKeys.done }}</button>
        </div>
        <p v-if="!apiKeys.length" class="st-muted">{{ st.apiKeys.none }}</p>
        <ul v-else class="st-keys">
          <li v-for="k in apiKeys" :key="k.id">
            <span class="st-key-text">
              <b>{{ k.name }}</b>
              <small>{{ k.hint }}… · {{ st.apiKeys.scopes[k.scope] }} · {{ k.last_used_at ? `${st.apiKeys.lastUsed} ${fmtUsed(k.last_used_at)}` : st.apiKeys.never }}</small>
            </span>
            <button type="button" class="btn btn-sm tm-delete" :class="{ sure: revokeId === k.id }" @click="revokeApiKey(k.id)">{{ revokeId === k.id ? st.apiKeys.sure : st.apiKeys.revoke }}</button>
          </li>
        </ul>
        <p class="st-muted">{{ st.apiKeys.privacy }}</p>
      </section>

      <!-- Invoice details -->
      <section class="st-card st-wide">
        <h2><AppIcon name="doc" /> {{ st.invoice.title }}</h2>
        <p class="st-note">{{ st.invoice.hint }}</p>
        <div class="st-invoice">
          <label v-for="f in INVOICE_FIELDS" :key="f" class="tp-field" :class="{ wide: f === 'address' || f === 'note' }">
            <span>{{ st.invoice.fields[f] }}</span>
            <textarea v-if="f === 'address' || f === 'note'" :value="invoice[f] ?? ''" rows="2" maxlength="400" @change="setInvoice(f, ($event.target as HTMLTextAreaElement).value)" />
            <input v-else :value="invoice[f] ?? (f === 'dueDays' ? '14' : '')" :inputmode="f === 'dueDays' ? 'numeric' : undefined" maxlength="120" @change="setInvoice(f, ($event.target as HTMLInputElement).value)">
          </label>
        </div>
      </section>

      <!-- Calendar access -->
      <section class="st-card">
        <h2><AppIcon name="calendar" /> {{ st.calAccess }}</h2>
        <p class="st-note">{{ calShared ? st.calAccessHint : st.calPrivate }}</p>
        <div v-if="loading" class="kb-loading"><span class="spinner" /></div>
        <template v-else-if="calShared">
          <label v-for="u in others" :key="u.id" class="kb-access-row">
            <span class="tp-avatar sm" :data-c="u.id % 3">{{ initial(u) }}</span>
            <span class="kb-access-name"><b>{{ u.name || u.username }}</b><small>@{{ u.username }}</small></span>
            <input type="checkbox" class="kb-check" :checked="sharedWith.includes(u.id)" @change="toggleCalendar(u.id)">
          </label>
          <p v-if="!others.length" class="st-note">{{ st.nobody }}</p>
          <h3>{{ st.sharedToMe }}</h3>
          <p v-if="!sharedToMe.length" class="st-note">{{ st.noneToMe }}</p>
          <ul v-else class="st-people">
            <li v-for="u in sharedToMe" :key="u.id"><span class="tp-avatar sm" :data-c="u.id % 3">{{ initial(u) }}</span>{{ u.name || u.username }}</li>
          </ul>
        </template>
      </section>

      <!-- Board access overview -->
      <section class="st-card st-wide">
        <h2><AppIcon name="users" /> {{ st.boards }}</h2>
        <p class="st-note">{{ st.boardsHint }}</p>
        <div v-if="loading" class="kb-loading"><span class="spinner" /></div>
        <template v-else>
          <ul class="st-boards">
            <li v-for="b in myBoards" :key="b.id">
              <button type="button" class="st-board" @click="openBoard(b.id)">
                <b><AppIcon :name="b.is_private ? 'lock' : 'users'" />{{ b.title }}</b>
                <span v-if="b.is_private" class="st-muted">{{ p.kanban.private }}</span>
                <span v-else class="kb-faces">
                  <span v-for="id in b.member_ids" :key="id" class="tp-avatar sm" :data-c="id % 3" :title="nameOf(id)?.name">{{ initial(nameOf(id)) }}</span>
                </span>
              </button>
            </li>
          </ul>
          <template v-if="sharedBoards.length">
            <h3>{{ st.boardsToMe }}</h3>
            <ul class="st-boards">
              <li v-for="b in sharedBoards" :key="b.id">
                <button type="button" class="st-board" @click="openBoard(b.id)">
                  <b><AppIcon name="users" />{{ b.title }}</b>
                  <span class="st-muted">{{ p.kanban.owner }}: {{ nameOf(b.created_by)?.name || nameOf(b.created_by)?.username }}</span>
                </button>
              </li>
            </ul>
          </template>
        </template>
      </section>
    </div>

    <Transition name="toast"><div v-if="saved || failed" class="tp-toast" role="status">{{ failed ? p.errorServer : st.saved }}</div></Transition>
  </div>
</template>

<style>
/* ===== Settings ===== */
.st-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; }
.st-card { padding: 22px; border-radius: var(--radius); background: var(--surface); border: 1px solid var(--line); box-shadow: var(--shadow); animation: tpUp .6s var(--ease) both; }
.st-card:nth-child(2) { animation-delay: .06s; }
.st-card:nth-child(3) { animation-delay: .12s; }
.st-wide { grid-column: 1 / -1; }
.st-card h2 { display: flex; align-items: center; gap: 8px; font-size: 1rem; font-weight: 800; margin-bottom: 6px; }
.st-card h2 .ico { width: 18px; height: 18px; color: var(--accent); }
.st-card h3 { margin: 16px 0 6px; font-size: .88rem; font-weight: 800; }
.st-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; padding: 12px 0; border-bottom: 1px solid var(--line); }
.st-row > span { font-weight: 700; font-size: .9rem; color: var(--ink-2); }
.st-row .ex-seg button { display: inline-flex; align-items: center; gap: 6px; }
.st-row .ex-seg .ico { width: 15px; height: 15px; }
.st-note { margin: 6px 0 10px; color: var(--muted); font-size: .82rem; font-weight: 600; }
.st-muted { color: var(--muted); font-size: .8rem; font-weight: 700; }
.st-ok { color: #0E9F85; font-size: .9rem; }
.st-version { font-family: ui-monospace, monospace; font-size: .82rem; color: var(--muted); }
.st-update { margin-top: 12px; }
.st-warn { color: #C2410C; }
.st-kinds { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 4px 12px; padding: 12px 0; border-bottom: 1px solid var(--line); }
.st-kind { display: flex; align-items: center; gap: 10px; min-height: 44px; font-weight: 700; font-size: .9rem; color: var(--ink-2); cursor: pointer; }
.st-quiet { display: inline-flex; align-items: center; gap: 6px; }
.st-quiet .tp-input, .st-at { width: 120px; }
.st-at:disabled { opacity: .5; }
.st-quiet .tp-input:disabled { opacity: .5; }
.st-invoice { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 0 12px; }
.st-invoice .wide { grid-column: 1 / -1; }
.st-invoice textarea { resize: vertical; font: inherit; }
.tp.dark .st-invoice input, .tp.dark .st-invoice textarea { background: var(--field); color: var(--ink); }
.st-limits { margin-top: 12px; font-size: .84rem; color: var(--ink-2); }
.st-limits summary { min-height: 44px; display: flex; align-items: center; cursor: pointer; font-weight: 800; color: var(--accent); }
.st-limits p { margin-top: 8px; line-height: 1.5; }
.tp.dark .st-quiet .tp-input { background: var(--field); color: var(--ink); }
.st-card .btn .ico { width: 16px; height: 16px; }
.st-people { display: flex; flex-wrap: wrap; gap: 8px; }
.st-people li { display: inline-flex; align-items: center; gap: 7px; padding: 5px 12px 5px 5px; border-radius: 999px; background: var(--bg-2); font-weight: 700; font-size: .85rem; }
.st-boards { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 8px; }
.st-board {
  width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 12px 14px; border-radius: 16px; cursor: pointer;
  border: 1px solid var(--line); background: var(--bg); color: var(--ink); text-align: left; transition: border-color .2s, transform .3s var(--ease);
}
.st-board:hover { border-color: var(--accent); transform: translateY(-2px); }
.st-board b { display: flex; align-items: center; gap: 7px; font-size: .9rem; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.st-board b .ico { flex: none; width: 15px; height: 15px; color: var(--muted); }
.st-keyform { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; gap: 8px; padding: 6px 0 12px; }
.st-newkey { display: grid; gap: 8px; margin-bottom: 12px; padding: 12px 14px; border-radius: 14px; background: rgba(25, 195, 166, .1); border: 1px solid rgba(25, 195, 166, .35); font-size: .86rem; }
.st-newkey > .btn { justify-self: start; }
.st-copyrow { display: flex; align-items: center; gap: 8px; }
.st-copyrow code { flex: 1; min-width: 0; padding: 8px 10px; border-radius: 10px; background: var(--surface); border: 1px solid var(--line-2); font-size: .78rem; overflow-wrap: anywhere; user-select: all; }
.st-keys { display: grid; gap: 6px; margin-bottom: 10px; }
.st-keys li { display: flex; align-items: center; gap: 10px; padding: 8px 8px 8px 12px; border-radius: 14px; background: var(--bg); border: 1px solid var(--line); }
.st-key-text { flex: 1; min-width: 0; display: grid; line-height: 1.3; }
.st-key-text b { font-size: .9rem; }
.st-key-text small { color: var(--muted); font-weight: 600; font-size: .76rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
@media (max-width: 860px) { .st-grid { grid-template-columns: 1fr; } }
@media (max-width: 640px) {
  .st-keyform { grid-template-columns: 1fr; }
  .st-copyrow { flex-direction: column; align-items: stretch; }
}
@media (max-width: 640px) {
  .st-card { padding: 18px 16px; }
  .st-row { flex-direction: column; align-items: stretch; }
  .st-row .ex-seg { justify-content: space-between; }
  .st-row .ex-seg button { flex: 1; justify-content: center; white-space: nowrap; padding: 0 6px; }
}
</style>
