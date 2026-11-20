<script setup lang="ts">
import { renderSVG } from 'uqr'
import { WORK_SCAN_QUERY, hm, type TeamUser, type WorkCodes, type WorkScan, type WorkScanResult, type WorkShift, type WorkShifts } from '~/composables/useTeam'

type View = 'week' | 'month'
type ScanNotice = { kind: WorkScanResult | 'foreign' | 'unknown'; shift: WorkShift | null }
type ShiftDraft = { id: number | null; start: string; end: string; note: string; open: boolean }
type Segment = { shift: WorkShift; left: number; width: number; own: boolean }

const VIEWS: View[] = ['week', 'month']
const MINUTE_MS = 60 * 1000
const HOUR_MS = 60 * MINUTE_MS
const DAY_MINUTES = 24 * 60
const TICK_MS = 30 * 1000
const TOAST_FOR_MS = 3500
const CONFIRM_FOR_MS = 3000
const LONG_SHIFT_MINUTES = 14 * 60
const DEFAULT_FIRST_HOUR = 8
const DEFAULT_LAST_HOUR = 18
const NEW_SHIFT_START_HOUR = 9
const NEW_SHIFT_END_HOUR = 17
const STATUS_FORBIDDEN = 403
const STATUS_NOT_FOUND = 404
const STATUS_CONFLICT = 409
const STATUS_INVALID = 422
const QR_OPTIONS = { border: 2, ecc: 'M' } as const

const { t } = useSite()
const { locale } = useI18n()
const localePath = useLocalePath()
const route = useRoute()
const router = useRouter()
const { api, user, users, synced } = useTeam()

const p = computed(() => t.value.panel)
const w = computed(() => t.value.panel.workHours)

const now = ref(Date.now())
let ticker: ReturnType<typeof setInterval> | undefined
onMounted(() => (ticker = setInterval(() => (now.value = Date.now()), TICK_MS)))
onBeforeUnmount(() => clearInterval(ticker))

const failed = ref('')
function showError(text: string) {
  failed.value = text
  setTimeout(() => (failed.value = ''), TOAST_FOR_MS)
}
const toast = (e: unknown) => showError(isOffline(e) ? p.value.offlineOnly : p.value.errorServer)

const view = ref<View>('week')
const anchor = ref(new Date())
const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate())
const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n)
const rangeStart = computed(() => {
  const d = midnight(anchor.value)
  return view.value === 'week' ? addDays(d, -((d.getDay() + 6) % 7)) : new Date(d.getFullYear(), d.getMonth(), 1)
})
const rangeEnd = computed(() => (view.value === 'week' ? addDays(rangeStart.value, 7) : new Date(rangeStart.value.getFullYear(), rangeStart.value.getMonth() + 1, 1)))
const days = computed(() => {
  const list: Date[] = []
  for (let d = rangeStart.value; d < rangeEnd.value; d = addDays(d, 1)) list.push(d)
  return list
})
function shiftRange(step: number) {
  const d = anchor.value
  anchor.value = view.value === 'week' ? addDays(d, step * 7) : new Date(d.getFullYear(), d.getMonth() + step, 1)
}
const showsNow = computed(() => now.value >= +rangeStart.value && now.value < +rangeEnd.value)
const rangeLabel = computed(() => {
  if (view.value === 'month') return rangeStart.value.toLocaleDateString(locale.value, { month: 'long', year: 'numeric' })
  const last = addDays(rangeEnd.value, -1)
  const from = rangeStart.value.toLocaleDateString(locale.value, { day: 'numeric', month: 'short' })
  return `${from} – ${last.toLocaleDateString(locale.value, { day: 'numeric', month: 'short', year: 'numeric' })}`
})

const shifts = ref<WorkShift[]>([])
const openShifts = ref<WorkShift[]>([])
const loading = ref(true)
async function load() {
  try {
    const data = await api<WorkShifts>('/work/shifts', { query: { from: rangeStart.value.toISOString(), to: rangeEnd.value.toISOString() } })
    shifts.value = data.shifts
    openShifts.value = data.open
  } catch (e) {
    toast(e)
  } finally {
    loading.value = false
  }
}
watch([rangeStart, rangeEnd], load)
watch(synced, load)

const team = computed<TeamUser[]>(() => (users.value.length ? users.value : user.value ? [user.value] : []))
const nameOf = (u: TeamUser) => u.name || u.username
const endOf = (s: WorkShift) => (s.end ? +new Date(s.end) : now.value)
const minutesOf = (from: number, to: number) => Math.max(0, Math.round((to - from) / MINUTE_MS))
const clockOf = (ms: number) => new Date(ms).toLocaleTimeString(locale.value, { hour: '2-digit', minute: '2-digit' })
const minuteOfDay = (ms: number) => {
  const d = new Date(ms)
  return d.getHours() * 60 + d.getMinutes()
}
const clockOfMinute = (minutes: number) => `${String(Math.floor(minutes / 60) % 24).padStart(2, '0')}:${String(Math.round(minutes % 60)).padStart(2, '0')}`

function clip(s: WorkShift, day: Date) {
  const dayStart = +day
  const from = Math.max(+new Date(s.start), dayStart)
  const to = Math.min(endOf(s), +addDays(day, 1))
  return to > from ? { from: (from - dayStart) / HOUR_MS, to: (to - dayStart) / HOUR_MS, minutes: minutesOf(from, to) } : null
}

const hourWindow = computed(() => {
  let first = DEFAULT_FIRST_HOUR
  let last = DEFAULT_LAST_HOUR
  for (const day of days.value) {
    for (const s of shifts.value) {
      const part = clip(s, day)
      if (!part) continue
      first = Math.min(first, Math.floor(part.from))
      last = Math.max(last, Math.ceil(part.to))
    }
  }
  return { first, last, span: last - first }
})
const hourTicks = computed(() => Array.from({ length: hourWindow.value.span + 1 }, (_, i) => hourWindow.value.first + i))
const percentOf = (hour: number) => ((hour - hourWindow.value.first) / hourWindow.value.span) * 100

const rows = computed(() => days.value.map((day) => {
  const lanes = team.value.map((member) => {
    const segments: Segment[] = []
    let minutes = 0
    for (const s of shifts.value) {
      if (s.user_id !== member.id) continue
      const part = clip(s, day)
      if (!part) continue
      minutes += part.minutes
      segments.push({ shift: s, left: percentOf(part.from), width: percentOf(part.to) - percentOf(part.from), own: s.user_id === user.value?.id })
    }
    return { member, segments, minutes }
  })
  const isToday = +day === +midnight(new Date(now.value))
  const nowAt = isToday ? percentOf((now.value - +day) / HOUR_MS) : null
  return { key: +day, day, isToday, lanes, nowAt: nowAt !== null && nowAt >= 0 && nowAt <= 100 ? nowAt : null }
}))

const average = (values: number[]) => (values.length ? values.reduce((a, b) => a + b, 0) / values.length : null)
const stats = computed(() => team.value.map((member) => {
  const lanes = rows.value.map((r) => ({ row: r, lane: r.lanes.find((l) => l.member.id === member.id) }))
  const total = lanes.reduce((sum, x) => sum + (x.lane?.minutes ?? 0), 0)
  const worked = lanes.filter((x) => x.lane?.minutes).length
  const starts: number[] = []
  const ends: number[] = []
  for (const { row, lane } of lanes) {
    const within = (ms: number) => ms >= +row.day && ms < +addDays(row.day, 1)
    const dayStarts = (lane?.segments ?? []).map((seg) => +new Date(seg.shift.start)).filter(within)
    const dayEnds = (lane?.segments ?? []).filter((seg) => seg.shift.end).map((seg) => +new Date(seg.shift.end!)).filter(within)
    if (dayStarts.length) starts.push(minuteOfDay(Math.min(...dayStarts)))
    if (dayEnds.length) ends.push(minuteOfDay(Math.max(...dayEnds)))
  }
  const mine = shifts.value.filter((s) => s.user_id === member.id)
  const open = openShifts.value.find((s) => s.user_id === member.id) ?? null
  const lastClosed = mine.filter((s) => s.end).sort((a, b) => +new Date(b.end!) - +new Date(a.end!))[0] ?? null
  const openMinutes = open ? minutesOf(+new Date(open.start), now.value) : 0
  return {
    member, total, worked, perDay: worked ? Math.round(total / worked) : 0, arrives: average(starts), leaves: average(ends),
    open, openMinutes, longOpen: openMinutes > LONG_SHIFT_MINUTES, lastClosed, own: member.id === user.value?.id,
  }
}))
const lastLeftText = (s: WorkShift) => {
  const end = new Date(s.end!)
  const sameDay = +midnight(end) === +midnight(new Date(now.value))
  return sameDay ? clockOf(+end) : `${end.toLocaleDateString(locale.value, { weekday: 'short', day: 'numeric' })} ${clockOf(+end)}`
}
const dayLabel = (d: Date) => d.toLocaleDateString(locale.value, view.value === 'week' ? { weekday: 'short', day: 'numeric', month: 'short' } : { weekday: 'short', day: 'numeric' })
const segmentTitle = (seg: Segment, member: TeamUser) => {
  const s = seg.shift
  const end = s.end ? clockOf(+new Date(s.end)) : w.value.shift.running
  const flags = [s.edited ? w.value.shift.edited : '', s.note].filter(Boolean).join(' · ')
  return `${nameOf(member)}: ${clockOf(+new Date(s.start))} – ${end} (${hm(minutesOf(+new Date(s.start), endOf(s)))})${flags ? ` · ${flags}` : ''}`
}

const scanNotice = ref<ScanNotice | null>(null)
async function handleScan(token: string) {
  const query = { ...route.query }
  delete query[WORK_SCAN_QUERY]
  await router.replace({ query })
  try {
    const r = await api<WorkScan>('/work/scan', { method: 'POST', body: { token } })
    scanNotice.value = { kind: r.result, shift: r.shift }
    // Leaving: ask what was done, so the shift is more than "was here"
    if (r.result === 'out' && r.shift) doneForm.value = { id: r.shift.id, note: r.shift.note }
  } catch (e) {
    const status = httpStatus(e)
    if (status === STATUS_FORBIDDEN) scanNotice.value = { kind: 'foreign', shift: null }
    else if (status === STATUS_NOT_FOUND) scanNotice.value = { kind: 'unknown', shift: null }
    else toast(e)
  }
}
const doneForm = ref<{ id: number; note: string } | null>(null)
const savingDone = ref(false)
async function saveDone() {
  const f = doneForm.value
  if (!f) return
  savingDone.value = true
  try {
    const shift = await api<WorkShift>(`/work/shifts/${f.id}`, { method: 'PATCH', body: { note: f.note } })
    if (scanNotice.value?.shift?.id === shift.id) scanNotice.value.shift = shift
    doneForm.value = null
    await load()
  } catch (e) {
    toast(e)
  } finally {
    savingDone.value = false
  }
}
const scanGood = computed(() => scanNotice.value?.kind === 'in' || scanNotice.value?.kind === 'out')
const scanDetail = computed(() => {
  const s = scanNotice.value?.shift
  if (!s) return ''
  const start = +new Date(s.start)
  return s.end ? `${w.value.scan.shift}: ${clockOf(start)} – ${clockOf(+new Date(s.end))} · ${hm(minutesOf(start, +new Date(s.end)))}` : `${w.value.atWork} ${clockOf(start)}`
})
onMounted(async () => {
  const token = route.query[WORK_SCAN_QUERY]
  if (typeof token === 'string' && token) await handleScan(token)
  await load()
})

const codes = ref<WorkCodes | null>(null)
const codesOpen = ref(false)
const confirmReset = ref(false)
const printing = ref(false)
const scanUrl = (token: string) => `${location.origin}${localePath('/panel/working-hours')}?${WORK_SCAN_QUERY}=${encodeURIComponent(token)}`
const qrIn = computed(() => (codes.value ? renderSVG(scanUrl(codes.value.code_in), QR_OPTIONS) : ''))
const qrOut = computed(() => (codes.value ? renderSVG(scanUrl(codes.value.code_out), QR_OPTIONS) : ''))
async function toggleCodes(event: Event) {
  codesOpen.value = (event.target as HTMLDetailsElement).open
  if (!codesOpen.value || codes.value) return
  try {
    codes.value = await api<WorkCodes>('/work/codes')
  } catch (e) {
    toast(e)
  }
}
async function resetCodes() {
  if (!confirmReset.value) {
    confirmReset.value = true
    setTimeout(() => (confirmReset.value = false), CONFIRM_FOR_MS)
    return
  }
  confirmReset.value = false
  try {
    codes.value = await api<WorkCodes>('/work/codes/reset', { method: 'POST' })
  } catch (e) {
    toast(e)
  }
}
async function printCodes() {
  printing.value = true
  await nextTick()
  window.addEventListener('afterprint', () => (printing.value = false), { once: true })
  window.print()
}

const pad = (n: number) => String(n).padStart(2, '0')
const toLocalInput = (ms: number) => {
  const d = new Date(ms)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}
const fromLocalInput = (value: string) => (value ? new Date(value).toISOString() : null)
const form = ref<ShiftDraft | null>(null)
const formError = ref('')
const confirmDelete = ref(false)
function openForm(s?: WorkShift) {
  formError.value = ''
  confirmDelete.value = false
  if (s) {
    form.value = { id: s.id, start: toLocalInput(+new Date(s.start)), end: s.end ? toLocalInput(+new Date(s.end)) : '', note: s.note, open: !s.end }
    return
  }
  const today = midnight(new Date(now.value))
  form.value = { id: null, start: toLocalInput(+today + NEW_SHIFT_START_HOUR * HOUR_MS), end: toLocalInput(+today + NEW_SHIFT_END_HOUR * HOUR_MS), note: '', open: false }
}
function formFailed(e: unknown) {
  const status = httpStatus(e)
  if (status === STATUS_CONFLICT) formError.value = w.value.shift.overlap
  else if (status === STATUS_INVALID) formError.value = w.value.shift.invalid
  else toast(e)
}
async function saveForm() {
  const f = form.value
  if (!f) return
  const start = fromLocalInput(f.start)
  const end = fromLocalInput(f.end)
  if (!start || (!end && !f.open)) {
    formError.value = w.value.shift.invalid
    return
  }
  try {
    if (f.id) await api(`/work/shifts/${f.id}`, { method: 'PATCH', body: { start, note: f.note, ...(end ? { end } : {}) } })
    else await api('/work/shifts', { method: 'POST', body: { start, end, note: f.note } })
    form.value = null
    await load()
  } catch (e) {
    formFailed(e)
  }
}
async function removeShift() {
  const id = form.value?.id
  if (!id) return
  if (!confirmDelete.value) {
    confirmDelete.value = true
    setTimeout(() => (confirmDelete.value = false), CONFIRM_FOR_MS)
    return
  }
  form.value = null
  await api(`/work/shifts/${id}`, { method: 'DELETE' }).catch(toast)
  await load()
}
</script>

<template>
  <div class="wh" :class="{ 'wh-printing': printing }">
    <header class="tp-head wh-no-print">
      <div>
        <h1>{{ w.title }} <small class="tp-beta wh-beta">{{ w.beta }}</small></h1>
        <p>{{ w.subtitle }}</p>
      </div>
      <button type="button" class="btn btn-ghost btn-sm" @click="openForm()"><AppIcon name="plus" /> {{ w.shift.add }}</button>
    </header>

    <Transition name="toast-fade">
      <div v-if="scanNotice" class="wh-scan wh-no-print" :class="scanGood ? 'good' : 'bad'" role="status">
        <span class="wh-scan-icon" aria-hidden="true"><AppIcon :name="scanGood ? 'check' : 'close'" /></span>
        <div>
          <b>{{ w.scan[scanNotice.kind] }}</b>
          <p v-if="scanDetail">{{ scanDetail }}</p>
        </div>
        <button type="button" class="tp-icon-btn sm" :aria-label="p.close" @click="scanNotice = null"><AppIcon name="close" /></button>
      </div>
    </Transition>

    <!-- After scanning out: what was done in this shift (saved as its note) -->
    <div v-if="doneForm" class="tm-overlay wh-no-print" @click.self="doneForm = null">
      <form class="tm" role="dialog" aria-modal="true" :aria-label="w.done.title" @submit.prevent="saveDone">
        <header class="tm-head">
          <h2>{{ w.done.title }}</h2>
          <button type="button" class="tp-icon-btn sm" :aria-label="p.close" @click="doneForm = null"><AppIcon name="close" /></button>
        </header>
        <p v-if="scanDetail" class="wh-done-shift">{{ scanDetail }}</p>
        <label class="tp-field">
          <span>{{ w.done.label }}</span>
          <textarea v-model="doneForm.note" rows="4" maxlength="300" :placeholder="w.done.placeholder" autofocus />
        </label>
        <small class="wh-done-count">{{ doneForm.note.length }} / 300</small>
        <footer class="tm-foot">
          <span />
          <div class="tm-foot-right">
            <button type="button" class="btn btn-ghost btn-sm" @click="doneForm = null">{{ w.done.skip }}</button>
            <button class="btn btn-primary btn-sm" :disabled="savingDone || !doneForm.note.trim()">{{ p.save }}</button>
          </div>
        </footer>
      </form>
    </div>

    <section class="wh-people wh-no-print">
      <article v-for="s in stats" :key="s.member.id" class="wh-person" :data-c="s.member.id % 3">
        <header>
          <span class="tp-avatar" :data-c="s.member.id % 3">{{ nameOf(s.member).charAt(0).toUpperCase() }}</span>
          <div class="wh-person-name">
            <b>{{ nameOf(s.member) }}</b>
            <small v-if="s.open" class="wh-live"><i />{{ w.atWork }} {{ clockOf(+new Date(s.open.start)) }} · {{ hm(s.openMinutes) }}</small>
            <small v-else>{{ w.notAtWork }}<template v-if="s.lastClosed"> · {{ w.lastLeft }} {{ lastLeftText(s.lastClosed) }}</template></small>
          </div>
        </header>
        <p v-if="s.longOpen" class="wh-warn">
          {{ w.forgotOut.replace('{h}', hm(s.openMinutes)) }}
          <button v-if="s.own && s.open" type="button" class="btn btn-ghost btn-sm" @click="openForm(s.open)">{{ w.fix }}</button>
        </p>
        <dl class="wh-figures">
          <div><dt>{{ w.total }}</dt><dd>{{ hm(s.total) }}</dd></div>
          <div><dt>{{ w.days }}</dt><dd>{{ s.worked }}</dd></div>
          <div><dt>{{ w.perDay }}</dt><dd>{{ s.worked ? hm(s.perDay) : '—' }}</dd></div>
          <div><dt>{{ w.arrives }}</dt><dd>{{ s.arrives === null ? '—' : `~${clockOfMinute(s.arrives)}` }}</dd></div>
          <div><dt>{{ w.leaves }}</dt><dd>{{ s.leaves === null ? '—' : `~${clockOfMinute(s.leaves)}` }}</dd></div>
        </dl>
      </article>
    </section>

    <section class="wh-chart wh-no-print">
      <header class="wh-bar">
        <div class="wh-seg" role="group">
          <button v-for="v in VIEWS" :key="v" type="button" :class="{ on: view === v }" :aria-pressed="view === v" @click="view = v">{{ w[v] }}</button>
        </div>
        <div class="wh-nav">
          <button type="button" class="tp-icon-btn sm" :aria-label="w.prev" :title="w.prev" @click="shiftRange(-1)"><AppIcon name="left" /></button>
          <b>{{ rangeLabel }}</b>
          <button type="button" class="tp-icon-btn sm" :aria-label="w.next" :title="w.next" @click="shiftRange(1)"><AppIcon name="right" /></button>
          <button v-if="!showsNow" type="button" class="btn btn-ghost btn-sm" @click="anchor = new Date()">{{ w.today }}</button>
        </div>
      </header>

      <div v-if="loading && !shifts.length" class="kb-loading"><span class="spinner" /></div>
      <div v-else class="wh-grid" :class="{ compact: view === 'month' }" :style="{ '--lanes': team.length }">
        <div class="wh-row wh-hours" aria-hidden="true">
          <span />
          <div class="wh-track">
            <span v-for="h in hourTicks" :key="h" :style="{ left: `${percentOf(h)}%` }">{{ pad(h % 24) }}</span>
          </div>
          <span />
        </div>
        <div v-for="r in rows" :key="r.key" class="wh-row" :class="{ today: r.isToday, weekend: [0, 6].includes(r.day.getDay()) }">
          <span class="wh-day">{{ dayLabel(r.day) }}</span>
          <div class="wh-track" :style="{ '--hours': hourWindow.span }">
            <div v-for="lane in r.lanes" :key="lane.member.id" class="wh-lane">
              <button
                v-for="seg in lane.segments"
                :key="seg.shift.id"
                type="button"
                class="wh-shift"
                :class="{ open: !seg.shift.end, edited: seg.shift.edited, own: seg.own }"
                :data-c="lane.member.id % 3"
                :style="{ left: `${seg.left}%`, width: `${seg.width}%` }"
                :title="segmentTitle(seg, lane.member)"
                :aria-label="segmentTitle(seg, lane.member)"
                :disabled="!seg.own"
                @click="openForm(seg.shift)"
              />
            </div>
            <i v-if="r.nowAt !== null" class="wh-now" :style="{ left: `${r.nowAt}%` }" />
          </div>
          <div class="wh-sums">
            <span v-for="lane in r.lanes" :key="lane.member.id" :data-c="lane.member.id % 3">{{ lane.minutes ? hm(lane.minutes) : '' }}</span>
          </div>
        </div>
        <p v-if="!shifts.length" class="al-empty">{{ w.empty }}</p>
      </div>
      <footer class="wh-legend">
        <span v-for="m in team" :key="m.id" :data-c="m.id % 3"><i />{{ nameOf(m) }}</span>
        <span class="wh-legend-edited"><i />{{ w.shift.edited }}</span>
      </footer>
    </section>

    <details class="wh-codes" @toggle="toggleCodes">
      <summary class="wh-no-print"><AppIcon name="qr" /> {{ w.codes.title }}</summary>
      <p class="wh-no-print">{{ w.codes.intro }}</p>
      <div v-if="codes" class="wh-qr-pair">
        <figure class="wh-qr in">
          <figcaption><b>{{ w.codes.in }}</b><span>{{ user ? nameOf(user) : '' }}</span></figcaption>
          <div class="wh-qr-img" v-html="qrIn" />
          <small>{{ w.codes.scanIn }}</small>
        </figure>
        <figure class="wh-qr out">
          <figcaption><b>{{ w.codes.out }}</b><span>{{ user ? nameOf(user) : '' }}</span></figcaption>
          <div class="wh-qr-img" v-html="qrOut" />
          <small>{{ w.codes.scanOut }}</small>
        </figure>
      </div>
      <div v-else-if="codesOpen" class="kb-loading"><span class="spinner" /></div>
      <div v-if="codes" class="wh-codes-actions wh-no-print">
        <button type="button" class="btn btn-primary btn-sm" @click="printCodes"><AppIcon name="print" /> {{ w.codes.print }}</button>
        <button type="button" class="btn btn-sm tm-delete" :class="{ sure: confirmReset }" @click="resetCodes">
          <AppIcon name="repeat" /> {{ confirmReset ? w.codes.resetSure : w.codes.reset }}
        </button>
      </div>
    </details>

    <div v-if="form" class="tm-overlay" @click.self="form = null">
      <form class="tm" role="dialog" aria-modal="true" :aria-label="w.shift.title" @submit.prevent="saveForm">
        <header class="tm-head">
          <h2>{{ form.id ? w.shift.title : w.shift.add }}</h2>
          <button type="button" class="tp-icon-btn sm" :aria-label="p.close" @click="form = null"><AppIcon name="close" /></button>
        </header>
        <div class="tm-row">
          <label class="tp-field"><span>{{ w.shift.start }}</span><input v-model="form.start" type="datetime-local" required></label>
          <label class="tp-field">
            <span>{{ w.shift.end }}</span>
            <input v-model="form.end" type="datetime-local" :required="!form.open">
          </label>
        </div>
        <p v-if="form.open" class="wh-hint">{{ w.shift.endHint }}</p>
        <label class="tp-field"><span>{{ w.shift.note }}</span><input v-model="form.note" maxlength="300"></label>
        <p v-if="formError" class="wh-form-error" role="alert">{{ formError }}</p>
        <footer class="tm-foot">
          <button v-if="form.id" type="button" class="btn btn-sm tm-delete" :class="{ sure: confirmDelete }" @click="removeShift"><AppIcon name="trash" /> {{ confirmDelete ? p.sure : p.delete }}</button>
          <div class="tm-foot-right">
            <button type="button" class="btn btn-ghost btn-sm" @click="form = null">{{ p.cancel }}</button>
            <button class="btn btn-primary btn-sm">{{ p.save }}</button>
          </div>
        </footer>
      </form>
    </div>

    <Transition name="toast"><div v-if="failed" class="tp-toast" role="status">{{ failed }}</div></Transition>
  </div>
</template>

<style>
.wh { display: grid; gap: 14px; }
.wh .btn .ico { width: 16px; height: 16px; }
.wh [data-c="0"] { --c: var(--accent); }
.wh [data-c="1"] { --c: var(--accent-2); }
.wh [data-c="2"] { --c: var(--accent-3); }
.wh-beta { vertical-align: middle; font-family: var(--font-body, inherit); letter-spacing: .04em; }

.wh-scan {
  display: flex; align-items: center; gap: 14px; padding: 16px 18px; border-radius: 18px; border: 1px solid var(--line);
  background: var(--surface); box-shadow: var(--shadow); animation: tpUp .5s var(--ease) both;
}
.wh-scan > div { flex: 1; min-width: 0; }
.wh-scan b { font-size: 1.15rem; font-weight: 800; }
.wh-scan p { color: var(--ink-2); font-weight: 600; margin-top: 2px; font-variant-numeric: tabular-nums; }
.wh-scan-icon { display: grid; place-items: center; width: 46px; height: 46px; border-radius: 50%; flex: none; color: #fff; }
.wh-scan-icon .ico { width: 24px; height: 24px; }
.wh-scan.good { border-color: rgba(25, 195, 166, .4); }
.wh-scan.good .wh-scan-icon { background: #19C3A6; }
.wh-scan.bad { border-color: rgba(229, 72, 77, .4); }
.wh-scan.bad .wh-scan-icon { background: #E5484D; }
.wh-done-shift { margin-bottom: 10px; color: var(--ink-2); font-weight: 700; font-variant-numeric: tabular-nums; }
.wh-done-count { display: block; margin-top: -6px; text-align: right; color: var(--muted); font-size: .76rem; font-weight: 600; }

.wh-people { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; }
.wh-person { display: grid; gap: 12px; padding: 16px; border-radius: 18px; background: var(--surface); border: 1px solid var(--line); border-top: 3px solid var(--c); }
.wh-person header { display: flex; align-items: center; gap: 10px; }
.wh-person-name { display: grid; min-width: 0; line-height: 1.3; }
.wh-person-name b { font-weight: 800; }
.wh-person-name small { color: var(--muted); font-weight: 700; font-size: .8rem; font-variant-numeric: tabular-nums; }
.wh-live { display: inline-flex; align-items: center; gap: 6px; color: #0E9F85 !important; }
.wh-live i { width: 8px; height: 8px; border-radius: 50%; background: #19C3A6; animation: tpPulse 1.8s ease-in-out infinite; }
.wh-warn { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 8px 12px; border-radius: 12px; background: rgba(245, 158, 11, .14); color: var(--ink-2); font-weight: 700; font-size: .84rem; }
.wh-figures { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 6px; }
.wh-figures div { display: grid; gap: 2px; }
.wh-figures dt { color: var(--muted); font-size: .7rem; font-weight: 800; text-transform: uppercase; letter-spacing: .04em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.wh-figures dd { font-weight: 800; font-size: 1.05rem; font-variant-numeric: tabular-nums; }
.wh-figures div:first-child dd { color: var(--c); font-size: 1.25rem; }

.wh-chart { padding: 14px 16px 12px; border-radius: 18px; background: var(--surface); border: 1px solid var(--line); }
.wh-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px; }
.wh-seg { display: inline-flex; padding: 3px; border-radius: 999px; background: var(--bg-2); }
.wh-seg button { min-height: 32px; padding: 0 14px; border: 0; border-radius: 999px; background: none; cursor: pointer; color: var(--ink-2); font: inherit; font-weight: 800; font-size: .84rem; }
.wh-seg button.on { background: var(--surface); color: var(--ink); box-shadow: 0 1px 3px rgba(0, 0, 0, .12); }
.wh-nav { display: flex; align-items: center; gap: 8px; }
.wh-nav b { min-width: 150px; text-align: center; font-weight: 800; font-size: .92rem; }

.wh-grid { display: grid; gap: 2px; }
.wh-row { display: grid; grid-template-columns: 92px minmax(0, 1fr) 56px; align-items: center; gap: 10px; padding: 4px 0; border-radius: 10px; }
.wh-row.weekend .wh-day { color: var(--muted); }
.wh-row.today { background: rgba(91, 75, 255, .06); }
.wh-row.today .wh-day { color: var(--accent); }
.wh-day { padding-left: 6px; font-weight: 800; font-size: .82rem; white-space: nowrap; }
.wh-track {
  position: relative; display: grid; gap: 3px; min-height: 22px; padding: 3px 0; border-radius: 8px;
  background-image: linear-gradient(to right, var(--line) 1px, transparent 1px);
  background-size: calc(100% / var(--hours, 10)) 100%; background-color: var(--bg);
}
.wh-hours .wh-track { background: none; min-height: 16px; }
.wh-hours .wh-track span { position: absolute; top: 0; transform: translateX(-50%); color: var(--muted); font-size: .7rem; font-weight: 700; font-variant-numeric: tabular-nums; }
.wh-hours .wh-track span:first-child { transform: none; }
.wh-hours .wh-track span:last-child { transform: translateX(-100%); }
.wh-lane { position: relative; height: 12px; }
.wh-shift {
  position: absolute; top: 0; bottom: 0; min-width: 3px; padding: 0; border: 0; border-radius: 4px; background: var(--c);
  cursor: default; transition: filter .15s, transform .15s;
}
.wh-shift.own { cursor: pointer; }
.wh-shift.own:hover { filter: brightness(1.12); transform: scaleY(1.25); }
.wh-shift:disabled { opacity: 1; }
.wh-shift.open { background: linear-gradient(to right, var(--c) 70%, color-mix(in srgb, var(--c) 35%, transparent)); animation: tpPulse 2.4s ease-in-out infinite; }
.wh-shift.edited { background: repeating-linear-gradient(135deg, var(--c) 0 6px, color-mix(in srgb, var(--c) 55%, transparent) 6px 10px); }
.wh-now { position: absolute; top: -3px; bottom: -3px; width: 2px; margin-left: -1px; border-radius: 2px; background: #E5484D; }
.wh-sums { display: grid; gap: 3px; text-align: right; font-size: .76rem; font-weight: 800; font-variant-numeric: tabular-nums; }
.wh-sums span { color: var(--c); min-height: 12px; line-height: 12px; }
.wh-grid.compact .wh-row { padding: 1px 0; }
.wh-grid.compact .wh-lane { height: 8px; }
.wh-grid.compact .wh-sums span { min-height: 8px; line-height: 8px; font-size: .68rem; }
.wh-grid.compact .wh-day { font-size: .74rem; }
.wh-legend { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 10px; color: var(--ink-2); font-size: .8rem; font-weight: 700; }
.wh-legend span { display: inline-flex; align-items: center; gap: 6px; }
.wh-legend i { width: 18px; height: 8px; border-radius: 3px; background: var(--c); }
.wh-legend-edited i { --c: var(--muted); background: repeating-linear-gradient(135deg, var(--c) 0 4px, transparent 4px 7px); }

.wh-codes { padding: 14px 16px; border-radius: 16px; background: var(--surface); border: 1px solid var(--line); font-size: .9rem; color: var(--ink-2); }
.wh-codes summary { display: flex; align-items: center; gap: 8px; min-height: 28px; cursor: pointer; font-weight: 800; color: var(--accent); }
.wh-codes summary .ico { width: 18px; height: 18px; }
.wh-codes > p { margin-top: 10px; line-height: 1.5; }
.wh-qr-pair { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-top: 14px; }
.wh-qr { display: grid; justify-items: center; gap: 10px; padding: 18px; border-radius: 18px; background: #fff; color: #111; border: 3px solid; }
.wh-qr.in { border-color: #19C3A6; }
.wh-qr.out { border-color: #E5484D; }
.wh-qr figcaption { display: grid; justify-items: center; line-height: 1.2; }
.wh-qr figcaption b { font-size: 1.4rem; font-weight: 900; text-transform: uppercase; letter-spacing: .06em; }
.wh-qr.in figcaption b { color: #0E9F85; }
.wh-qr.out figcaption b { color: #E5484D; }
.wh-qr figcaption span { font-weight: 700; color: #555; }
.wh-qr-img { width: min(240px, 100%); aspect-ratio: 1; }
.wh-qr-img svg { display: block; width: 100%; height: 100%; }
.wh-qr small { color: #555; font-weight: 700; }
.wh-codes-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.wh-hint { margin-top: -4px; color: var(--muted); font-size: .8rem; font-weight: 600; }
.wh-form-error { padding: 8px 12px; border-radius: 12px; background: rgba(229, 72, 77, .1); color: #E5484D; font-weight: 700; font-size: .86rem; }

@media (max-width: 640px) {
  .wh-figures { grid-template-columns: repeat(3, minmax(0, 1fr)); row-gap: 10px; }
  .wh-row { grid-template-columns: 54px minmax(0, 1fr) 40px; gap: 6px; }
  .wh-day { padding-left: 2px; font-size: .72rem; white-space: normal; line-height: 1.15; }
  .wh-hours .wh-track span:nth-child(even) { visibility: hidden; }
  .wh-nav b { min-width: 0; font-size: .84rem; }
  .wh-chart { margin-inline: -16px; border-radius: 0; border-inline: 0; padding-inline: 12px; }
}

@media print {
  .wh-printing .wh-no-print, .wh-printing > :not(.wh-codes) { display: none !important; }
  .wh-printing .wh-codes { border: 0; padding: 0; background: none; }
  .wh-printing .wh-qr-pair { grid-template-columns: 1fr 1fr; gap: 24px; margin: 0; }
  .wh-printing .wh-qr { break-inside: avoid; padding: 28px; }
  .wh-printing .wh-qr-img { width: 7cm; }
}
</style>
