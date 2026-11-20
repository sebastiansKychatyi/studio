<script setup lang="ts">
import { CV_FILE_TYPES, CV_MAX_BYTES, JOB_CURRENCIES, JOB_STATUSES, JOB_VIA_CLAUDE, SALARY_PERIODS, WORK_FORMATS, type JobDuplicate, type JobStatus, type TeamCv, type TeamJob, type WorkFormat } from '~/composables/useTeam'

type SortKey = 'company' | 'position' | 'salary' | 'status' | 'applied_on'
type JobDraft = Omit<TeamJob, 'id' | 'salary_min' | 'salary_max' | 'via' | 'added_by' | 'got_interview' | 'created_at' | 'updated_at' | 'applied_on'> & {
  id: number | null; salary_min: string; salary_max: string; applied_on: string
}

const { t } = useSite()
const { locale } = useI18n()
const localePath = useLocalePath()
const { api, synced } = useTeam()

const p = computed(() => t.value.panel)
const j = computed(() => t.value.panel.jobs)
const COLUMNS: { key: SortKey | null; label: () => string }[] = [
  { key: 'company', label: () => j.value.company },
  { key: 'position', label: () => j.value.position },
  { key: 'salary', label: () => j.value.salary },
  { key: null, label: () => j.value.format },
  { key: null, label: () => j.value.location },
  { key: 'status', label: () => j.value.status },
  { key: 'applied_on', label: () => j.value.applied },
  { key: null, label: () => j.value.source },
  { key: null, label: () => j.value.cv.column },
]
const COPIED_FOR_MS = 2000
const TOAST_FOR_MS = 3500
const CONFIRM_FOR_MS = 3000
const MIN_SENT_FOR_BEST = 3
const BYTES_PER_KB = 1024
const BYTES_PER_MB = BYTES_PER_KB * BYTES_PER_KB

// Other people of the team: what they may do with my job search, and I with theirs (edit = helps: adds and changes)
type ShareLevel = 'none' | 'view' | 'edit'
interface ShareUser { id: number; username: string; name: string; mine: ShareLevel; theirs: ShareLevel }
const SHARE_LEVELS: ShareLevel[] = ['none', 'view', 'edit']

const jobs = ref<TeamJob[]>([])
const cvs = ref<TeamCv[]>([])
const loading = ref(true)
const failed = ref('')
function showError(text: string) {
  failed.value = text
  setTimeout(() => (failed.value = ''), TOAST_FOR_MS)
}
const toast = (e: unknown) => showError(isOffline(e) ? p.value.offlineOnly : p.value.errorServer)

const people = ref<ShareUser[]>([])
const owner = ref<number | null>(null)  // null = my own job search
const viewing = computed(() => people.value.find((u) => u.id === owner.value) || null)
const helping = computed(() => viewing.value?.theirs === 'edit')  // someone else's table that I may change
const readonly = computed(() => owner.value !== null && !helping.value)
const others = computed(() => owner.value !== null)  // CVs, keys and deleting stay with the owner
const viewable = computed(() => people.value.filter((u) => u.theirs !== 'none'))
const sharedWith = computed(() => people.value.filter((u) => u.mine !== 'none'))
const personName = (u: ShareUser) => u.name || u.username
const ownerName = computed(() => (viewing.value ? personName(viewing.value) : ''))
// Who added an application: a helper's name, "you" when I added it to someone else's table
function addedBy(x: TeamJob) {
  if (!x.added_by) return ''
  const u = people.value.find((p) => p.id === x.added_by)
  return u ? personName(u) : j.value.share.you
}
const ownerQuery = () => (owner.value === null ? {} : { owner: owner.value })

async function load() {
  try {
    const query = ownerQuery()
    ;[jobs.value, cvs.value] = await Promise.all([api<TeamJob[]>('/jobs', { query }), api<TeamCv[]>('/jobs/cvs', { query })])
  } catch (e) {
    // They stopped sharing meanwhile: back to my own
    if (owner.value !== null && (e as { status?: number }).status === 404) {
      owner.value = null
      loadPeople()
      return load()
    }
    toast(e)
  } finally {
    loading.value = false
  }
}
async function loadPeople() {
  people.value = await api<ShareUser[]>('/jobs/shares').catch(() => [])
}
onMounted(() => {
  load()
  loadPeople()
})
watch(synced, load)

function showOwner(id: number | null) {
  if (id === owner.value) return
  owner.value = id
  cvFilter.value = null
  form.value = null
  jobs.value = []
  cvs.value = []
  loading.value = true
  load()
}
async function setShare(u: ShareUser, level: ShareLevel) {
  const before = u.mine
  u.mine = level
  try {
    if (level === 'none') await api(`/jobs/shares/${u.id}`, { method: 'DELETE' })
    else await api(`/jobs/shares/${u.id}`, { method: 'PUT', body: { edit: level === 'edit' } })
  } catch (e) {
    u.mine = before
    toast(e)
  }
}

const search = ref('')
const status = ref<JobStatus | ''>('')
const format = ref<WorkFormat | ''>('')
const cvFilter = ref<number | null>(null)
const sortKey = ref<SortKey>('applied_on')
const sortDesc = ref(true)
function sortBy(key: SortKey) {
  sortDesc.value = sortKey.value === key ? !sortDesc.value : key === 'applied_on' || key === 'salary'
  sortKey.value = key
}
const sortValue: Record<SortKey, (x: TeamJob) => string | number> = {
  company: (x) => x.company.toLocaleLowerCase(),
  position: (x) => x.position.toLocaleLowerCase(),
  salary: (x) => x.salary_max ?? x.salary_min ?? -1,
  status: (x) => JOB_STATUSES.indexOf(x.status),
  applied_on: (x) => x.applied_on ?? x.created_at,
}
const counts = computed(() => Object.fromEntries(JOB_STATUSES.map((s) => [s, jobs.value.filter((x) => x.status === s).length])) as Record<JobStatus, number>)
const shown = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  const value = sortValue[sortKey.value]
  const direction = sortDesc.value ? -1 : 1
  return jobs.value
    .filter((x) => (!status.value || x.status === status.value) && (!format.value || x.work_format === format.value) && (cvFilter.value === null || x.cv_id === cvFilter.value)
      && (!query || [x.company, x.position, x.location, x.source, x.note].some((v) => v.toLocaleLowerCase().includes(query))))
    .sort((a, b) => (value(a) > value(b) ? direction : value(a) < value(b) ? -direction : b.id - a.id))
})

function amount(n: number, currency: string) {
  try {
    return new Intl.NumberFormat(locale.value, { style: 'currency', currency, currencyDisplay: 'narrowSymbol', maximumFractionDigits: 0 }).format(n)
  } catch {
    return `${Math.round(n)} ${currency}`
  }
}
function salaryText(x: TeamJob) {
  if (x.salary_min === null && x.salary_max === null) return '—'
  const range = x.salary_min !== null && x.salary_max !== null && x.salary_min !== x.salary_max
    ? `${amount(x.salary_min, x.currency)}–${amount(x.salary_max, x.currency)}`
    : amount((x.salary_max ?? x.salary_min)!, x.currency)
  return `${range} ${j.value.periods[x.salary_period]}`
}
const fmtDay = (s: string | null) => (s ? new Date(`${s}T12:00:00`).toLocaleDateString(locale.value, { day: 'numeric', month: 'short' }) : '—')
const safeUrl = (url: string) => (/^https?:\/\//i.test(url) ? url : `https://${url}`)

async function setStatus(x: TeamJob, next: JobStatus) {
  if (readonly.value) return
  try {
    Object.assign(x, await api<TeamJob>(`/jobs/${x.id}`, { method: 'PATCH', body: { status: next } }))
  } catch (e) {
    toast(e)
    await load()
  }
}

const form = ref<JobDraft | null>(null)
const duplicates = ref<JobDuplicate[]>([])
const confirmDelete = ref(false)
const blankDraft = (): JobDraft => ({
  id: null, position: '', company: '', url: '', location: '', work_format: '', salary_min: '', salary_max: '', currency: 'EUR',
  salary_period: 'month', source: '', status: 'applied', applied_on: '', cv_id: cvFilter.value, contact: '', note: '',
})
function openForm(x?: TeamJob) {
  duplicates.value = []
  confirmDelete.value = false
  form.value = x
    ? { ...x, salary_min: x.salary_min === null ? '' : String(x.salary_min), salary_max: x.salary_max === null ? '' : String(x.salary_max), applied_on: x.applied_on ?? '' }
    : blankDraft()
}
const toNumber = (s: string) => {
  const n = Number(s.replace(/\s/g, '').replace(',', '.'))
  return s.trim() && Number.isFinite(n) ? n : null
}
async function saveForm(allowDuplicate = false) {
  const f = form.value
  if (readonly.value) return (form.value = null)
  if (!f?.position.trim() || !f.company.trim()) return
  const { id, ...rest } = f
  const body = { ...rest, salary_min: toNumber(f.salary_min), salary_max: toNumber(f.salary_max), applied_on: f.applied_on || null }
  try {
    if (id) await api(`/jobs/${id}`, { method: 'PATCH', body })
    else await api('/jobs', { method: 'POST', body: { ...body, allow_duplicate: allowDuplicate }, query: ownerQuery() })
    form.value = null
    await load()
  } catch (e) {
    const detail = (e as { data?: { detail?: { matches?: JobDuplicate[] } } }).data?.detail
    if (detail?.matches) duplicates.value = detail.matches
    else toast(e)
  }
}
async function removeJob() {
  const id = form.value?.id
  if (!id) return
  if (!confirmDelete.value) {
    confirmDelete.value = true
    setTimeout(() => (confirmDelete.value = false), CONFIRM_FOR_MS)
    return
  }
  form.value = null
  await api(`/jobs/${id}`, { method: 'DELETE' }).catch(toast)
  await load()
}

const cvNames = computed(() => new Map(cvs.value.map((cv) => [cv.id, cv.name])))
const interviewRate = (cv: TeamCv) => (cv.sent ? Math.round((cv.interviews / cv.sent) * 100) : null)
const bestCvId = computed(() => {
  const rated = cvs.value.filter((cv) => cv.sent >= MIN_SENT_FOR_BEST)
  if (rated.length < 2) return null
  return rated.reduce((best, cv) => (interviewRate(cv)! > interviewRate(best)! ? cv : best)).id
})
const fileSize = (bytes: number) => (bytes >= BYTES_PER_MB ? `${(bytes / BYTES_PER_MB).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / BYTES_PER_KB))} KB`)
const cvFileUrl = (cv: TeamCv) => `/api/team/jobs/cvs/${cv.id}/file`
const reloadCvs = async () => (cvs.value = await api<TeamCv[]>('/jobs/cvs', { query: ownerQuery() }))

const cvInput = ref<HTMLInputElement | null>(null)
const uploading = ref(false)
async function uploadCv(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (file.size > CV_MAX_BYTES) return showError(j.value.cv.tooLarge)
  uploading.value = true
  try {
    await $fetch('/api/team/jobs/cvs', { method: 'POST', query: { filename: file.name }, body: file, headers: { 'Content-Type': file.type || 'application/octet-stream' } })
    await reloadCvs()
  } catch (e) {
    toast(e)
  } finally {
    uploading.value = false
  }
}

const renamingCv = ref<number | null>(null)
const cvNameDraft = ref('')
function startRename(cv: TeamCv) {
  renamingCv.value = cv.id
  cvNameDraft.value = cv.name
}
async function renameCv(cv: TeamCv) {
  const name = cvNameDraft.value.trim()
  renamingCv.value = null
  if (!name || name === cv.name) return
  try {
    Object.assign(cv, await api<TeamCv>(`/jobs/cvs/${cv.id}`, { method: 'PATCH', body: { name } }))
  } catch (e) {
    toast(e)
  }
}

const deletingCv = ref<number | null>(null)
async function deleteCv(cv: TeamCv) {
  if (deletingCv.value !== cv.id) {
    deletingCv.value = cv.id
    setTimeout(() => deletingCv.value === cv.id && (deletingCv.value = null), CONFIRM_FOR_MS)
    return
  }
  deletingCv.value = null
  if (cvFilter.value === cv.id) cvFilter.value = null
  await api(`/jobs/cvs/${cv.id}`, { method: 'DELETE' }).catch(toast)
  await load()
}

const copied = ref(false)
async function copyPrompt() {
  await navigator.clipboard.writeText(j.value.claude.promptText)
  copied.value = true
  setTimeout(() => (copied.value = false), COPIED_FOR_MS)
}
</script>

<template>
  <div class="jb">
    <header class="tp-head">
      <div>
        <h1>{{ j.title }}</h1>
        <p>{{ j.subtitle }}</p>
      </div>
      <button v-if="!readonly" type="button" class="btn btn-primary btn-sm" @click="openForm()"><AppIcon name="plus" /> {{ j.newJob }}</button>
    </header>

    <!-- Whose job search: mine, or of someone who shares theirs with me -->
    <nav v-if="viewable.length" class="jb-owners" :aria-label="j.share.whose">
      <button type="button" :class="{ on: owner === null }" :aria-pressed="owner === null" @click="showOwner(null)"><AppIcon name="user" /> {{ j.share.mine }}</button>
      <button v-for="u in viewable" :key="u.id" type="button" :class="{ on: owner === u.id }" :aria-pressed="owner === u.id" @click="showOwner(u.id)">
        <AppIcon name="users" /> {{ personName(u) }}
      </button>
    </nav>
    <p v-if="readonly" class="jb-readonly"><AppIcon name="lock" /> {{ j.share.readonly.replace('{name}', ownerName) }}</p>
    <p v-else-if="helping" class="jb-readonly help"><AppIcon name="users" /> {{ j.share.helping.replaceAll('{name}', ownerName) }}</p>

    <!-- Who may see my job search -->
    <details v-if="!others && people.length" class="jb-claude jb-share">
      <summary><AppIcon name="users" /> {{ j.share.title }}<small v-if="sharedWith.length">{{ sharedWith.map(personName).join(', ') }}</small></summary>
      <p>{{ j.share.intro }}</p>
      <ul class="jb-share-list">
        <li v-for="u in people" :key="u.id">
          <b>{{ personName(u) }}</b>
          <div class="jb-levels" role="radiogroup" :aria-label="personName(u)">
            <button v-for="lv in SHARE_LEVELS" :key="lv" type="button" role="radio" :aria-checked="u.mine === lv" :class="{ on: u.mine === lv }" @click="setShare(u, lv)">
              {{ j.share.levels[lv] }}
            </button>
          </div>
          <small v-if="u.theirs !== 'none'">{{ u.theirs === 'edit' ? j.share.theyLetHelp : j.share.theyShare }}</small>
        </li>
      </ul>
    </details>

    <details v-if="!others" class="jb-claude">
      <summary><AppIcon name="bot" /> {{ j.claude.title }}</summary>
      <p>{{ j.claude.intro }}</p>
      <ol>
        <li v-for="step in j.claude.steps" :key="step">{{ step }}</li>
      </ol>
      <div class="jb-prompt">
        <b>{{ j.claude.prompt }}</b>
        <p>{{ j.claude.promptText }}</p>
        <div class="jb-prompt-actions">
          <button type="button" class="btn btn-ghost btn-sm" @click="copyPrompt"><AppIcon :name="copied ? 'check' : 'copy'" /> {{ copied ? j.claude.copied : j.claude.copy }}</button>
          <NuxtLink :to="`${localePath('/panel/settings')}#api-keys`" class="btn btn-ghost btn-sm"><AppIcon name="plug" /> {{ j.claude.keys }}</NuxtLink>
        </div>
      </div>
    </details>

    <section class="jb-cvs" :aria-label="j.cv.title">
      <header class="jb-cvs-head">
        <h2><AppIcon name="doc" /> {{ j.cv.title }}</h2>
        <button v-if="!others" type="button" class="btn btn-ghost btn-sm" :disabled="uploading" @click="cvInput?.click()">
          <AppIcon name="plus" /> {{ uploading ? j.cv.uploading : j.cv.upload }}
        </button>
        <input ref="cvInput" type="file" :accept="CV_FILE_TYPES" hidden @change="uploadCv">
      </header>
      <p v-if="!cvs.length" class="jb-cvs-empty">{{ j.cv.empty }}</p>
      <ul v-else class="jb-cv-list">
        <li v-for="cv in cvs" :key="cv.id" class="jb-cv" :class="{ on: cvFilter === cv.id }">
          <form v-if="renamingCv === cv.id" class="jb-cv-rename" @submit.prevent="renameCv(cv)">
            <input v-model="cvNameDraft" class="tp-input" maxlength="80" :aria-label="j.cv.name" autofocus @keydown.esc="renamingCv = null" @blur="renameCv(cv)">
          </form>
          <button v-else type="button" class="jb-cv-pick" :aria-pressed="cvFilter === cv.id" :title="j.cv.filter" @click="cvFilter = cvFilter === cv.id ? null : cv.id">
            <span class="jb-cv-name">{{ cv.name }}<span v-if="cv.id === bestCvId" class="jb-cv-best">{{ j.cv.best }}</span></span>
            <small>{{ cv.filename }} · {{ fileSize(cv.size) }}</small>
          </button>
          <div class="jb-cv-stats">
            <span><b>{{ cv.sent }}</b> {{ j.cv.sent }}</span>
            <span><b>{{ cv.interviews }}</b> {{ j.cv.interviews }}<em v-if="interviewRate(cv) !== null">{{ interviewRate(cv) }}%</em></span>
            <span><b>{{ cv.offers }}</b> {{ j.cv.offers }}</span>
          </div>
          <div class="jb-cv-actions">
            <a :href="cvFileUrl(cv)" target="_blank" rel="noopener" class="tp-icon-btn sm" :title="j.cv.open" :aria-label="j.cv.open"><AppIcon name="download" /></a>
            <button v-if="!others" type="button" class="tp-icon-btn sm" :title="j.cv.rename" :aria-label="j.cv.rename" @click="startRename(cv)"><AppIcon name="edit" /></button>
            <button v-if="!others" type="button" class="btn btn-sm tm-delete" :class="{ sure: deletingCv === cv.id }" :aria-label="p.delete" @click="deleteCv(cv)">
              <AppIcon name="trash" /><template v-if="deletingCv === cv.id"> {{ p.sure }}</template>
            </button>
          </div>
        </li>
      </ul>
    </section>

    <input v-model="search" class="tp-input jb-search" type="search" :placeholder="j.search" :aria-label="j.search">
    <div class="jb-filters">
      <button type="button" :class="{ on: !status }" @click="status = ''">{{ j.all }} <small>{{ jobs.length }}</small></button>
      <button v-for="s in JOB_STATUSES" :key="s" type="button" :data-s="s" :class="{ on: status === s }" @click="status = status === s ? '' : s">
        {{ j.statuses[s] }} <small>{{ counts[s] }}</small>
      </button>
      <span class="jb-filters-gap" />
      <button v-for="f in WORK_FORMATS" :key="f" type="button" :class="{ on: format === f }" @click="format = format === f ? '' : f">{{ j.formats[f] }}</button>
    </div>

    <div v-if="loading && !jobs.length" class="kb-loading"><span class="spinner" /></div>
    <p v-else-if="!shown.length" class="al-empty">{{ jobs.length ? j.nothingFound : j.empty }}</p>
    <template v-else>
    <!-- Phones and narrow tablets: one card per application instead of the wide table -->
    <ul class="jb-cards">
      <li v-for="x in shown" :key="x.id" class="jb-card" :class="x.status">
        <button type="button" class="jb-card-main" @click="openForm(x)">
          <span class="jb-card-top">
            <b>{{ x.company }}</b>
            <AppIcon v-if="x.via === JOB_VIA_CLAUDE" name="bot" class="jb-claude-mark" :title="j.byClaude" :aria-label="j.byClaude" />
            <span v-if="addedBy(x)" class="jb-by">+ {{ addedBy(x) }}</span>
            <small>{{ fmtDay(x.applied_on) }}</small>
          </span>
          <span class="jb-card-pos">{{ x.position }}</span>
          <span class="jb-card-meta">
            <span v-if="x.salary_min !== null || x.salary_max !== null" class="jb-num">{{ salaryText(x) }}</span>
            <span v-if="x.work_format" class="jb-chip">{{ j.formats[x.work_format] }}</span>
            <span v-if="x.location">{{ x.location }}</span>
            <span v-if="x.source">{{ x.source }}</span>
            <span v-if="x.cv_id" class="jb-card-cv"><AppIcon name="doc" /> {{ cvNames.get(x.cv_id) }}</span>
          </span>
        </button>
        <div class="jb-card-actions">
          <span v-if="readonly" class="jb-status" :data-s="x.status">{{ j.statuses[x.status] }}</span>
          <select v-else class="jb-status" :data-s="x.status" :value="x.status" :aria-label="j.status" @change="setStatus(x, ($event.target as HTMLSelectElement).value as JobStatus)">
            <option v-for="s in JOB_STATUSES" :key="s" :value="s">{{ j.statuses[s] }}</option>
          </select>
          <a v-if="x.url" :href="safeUrl(x.url)" target="_blank" rel="noopener noreferrer" class="tp-icon-btn sm" :title="j.open" :aria-label="j.open"><AppIcon name="arrow" /></a>
        </div>
      </li>
    </ul>
    <div class="jb-table-wrap">
      <table class="jb-table">
        <thead>
          <tr>
            <th v-for="col in COLUMNS" :key="col.label()" :aria-sort="col.key && sortKey === col.key ? (sortDesc ? 'descending' : 'ascending') : undefined">
              <button v-if="col.key" type="button" class="jb-sort" :class="{ on: sortKey === col.key }" @click="sortBy(col.key)">
                {{ col.label() }}<span v-if="sortKey === col.key" aria-hidden="true">{{ sortDesc ? '↓' : '↑' }}</span>
              </button>
              <template v-else>{{ col.label() }}</template>
            </th>
            <th><span class="sr-only">{{ j.open }}</span></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="x in shown" :key="x.id" :class="x.status" @click="openForm(x)">
            <td class="jb-company">
              <b>{{ x.company }}</b>
              <AppIcon v-if="x.via === JOB_VIA_CLAUDE" name="bot" class="jb-claude-mark" :title="j.byClaude" :aria-label="j.byClaude" />
              <span v-if="addedBy(x)" class="jb-by" :title="j.share.addedBy.replace('{name}', addedBy(x))">+ {{ addedBy(x) }}</span>
            </td>
            <td class="jb-position">{{ x.position }}</td>
            <td class="jb-num">{{ salaryText(x) }}</td>
            <td><span v-if="x.work_format" class="jb-chip">{{ j.formats[x.work_format] }}</span></td>
            <td class="jb-muted">{{ x.location }}</td>
            <td @click.stop>
              <span v-if="readonly" class="jb-status" :data-s="x.status">{{ j.statuses[x.status] }}</span>
              <select v-else class="jb-status" :data-s="x.status" :value="x.status" :aria-label="j.status" @change="setStatus(x, ($event.target as HTMLSelectElement).value as JobStatus)">
                <option v-for="s in JOB_STATUSES" :key="s" :value="s">{{ j.statuses[s] }}</option>
              </select>
            </td>
            <td class="jb-num">{{ fmtDay(x.applied_on) }}</td>
            <td class="jb-muted">{{ x.source }}</td>
            <td class="jb-muted">{{ x.cv_id ? cvNames.get(x.cv_id) : '' }}</td>
            <td @click.stop>
              <a v-if="x.url" :href="safeUrl(x.url)" target="_blank" rel="noopener noreferrer" class="tp-icon-btn sm" :title="j.open" :aria-label="j.open"><AppIcon name="arrow" /></a>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    </template>

    <div v-if="form" class="tm-overlay" @click.self="form = null">
      <form class="tm" role="dialog" aria-modal="true" :aria-label="j.job" @submit.prevent="saveForm()">
        <header class="tm-head">
          <h2>{{ form.id ? form.company : j.newJob }}</h2>
          <button type="button" class="tp-icon-btn sm" :aria-label="p.close" @click="form = null"><AppIcon name="close" /></button>
        </header>
        <!-- Someone else's application: shown, not editable -->
        <fieldset class="jb-fieldset" :disabled="readonly">
        <div class="tm-row">
          <label class="tp-field"><span>{{ j.company }}</span><input v-model="form.company" required maxlength="160"></label>
          <label class="tp-field"><span>{{ j.position }}</span><input v-model="form.position" required maxlength="160"></label>
        </div>
        <div v-if="duplicates.length" class="jb-dup" role="alert">
          <b>{{ j.duplicate }}</b>
          <ul>
            <li v-for="d in duplicates" :key="d.id">{{ d.company }} · {{ d.position }} · {{ j.statuses[d.status] }}<template v-if="d.applied_on"> · {{ fmtDay(d.applied_on) }}</template></li>
          </ul>
          <button type="button" class="btn btn-ghost btn-sm" @click="saveForm(true)">{{ j.addAnyway }}</button>
        </div>
        <div class="tm-row">
          <label class="tp-field"><span>{{ j.url }}</span><input v-model="form.url" type="url" maxlength="500" placeholder="https://"></label>
          <label class="tp-field">
            <span>{{ j.cv.column }}</span>
            <select v-model="form.cv_id"><option :value="null">—</option><option v-for="cv in cvs" :key="cv.id" :value="cv.id">{{ cv.name }}</option></select>
          </label>
        </div>
        <div class="sd-grid3 jb-salary">
          <label class="tp-field"><span>{{ j.salaryFrom }}</span><input v-model="form.salary_min" inputmode="decimal" placeholder="—"></label>
          <label class="tp-field"><span>{{ j.salaryTo }}</span><input v-model="form.salary_max" inputmode="decimal" placeholder="—"></label>
          <label class="tp-field">
            <span>{{ j.currency }} / {{ j.period }}</span>
            <span class="jb-pair">
              <select v-model="form.currency"><option v-for="c in JOB_CURRENCIES" :key="c">{{ c }}</option></select>
              <select v-model="form.salary_period"><option v-for="s in SALARY_PERIODS" :key="s" :value="s">{{ j.periodNames[s] }}</option></select>
            </span>
          </label>
        </div>
        <div class="sd-grid3">
          <label class="tp-field">
            <span>{{ j.format }}</span>
            <select v-model="form.work_format"><option value="">—</option><option v-for="f in WORK_FORMATS" :key="f" :value="f">{{ j.formats[f] }}</option></select>
          </label>
          <label class="tp-field"><span>{{ j.location }}</span><input v-model="form.location" maxlength="120"></label>
          <label class="tp-field"><span>{{ j.source }}</span><input v-model="form.source" maxlength="60" :placeholder="j.sourcePh"></label>
        </div>
        <div class="sd-grid3">
          <label class="tp-field">
            <span>{{ j.status }}</span>
            <select v-model="form.status"><option v-for="s in JOB_STATUSES" :key="s" :value="s">{{ j.statuses[s] }}</option></select>
          </label>
          <label class="tp-field"><span>{{ j.applied }}</span><input v-model="form.applied_on" type="date"></label>
          <label class="tp-field"><span>{{ j.contact }}</span><input v-model="form.contact" maxlength="200" :placeholder="j.contactPh"></label>
        </div>
        <label class="tp-field"><span>{{ j.note }}</span><textarea v-model="form.note" rows="3" maxlength="10000" /></label>
        </fieldset>
        <footer v-if="readonly" class="tm-foot">
          <div class="tm-foot-right"><button type="button" class="btn btn-ghost btn-sm" @click="form = null">{{ p.close }}</button></div>
        </footer>
        <footer v-else class="tm-foot">
          <button v-if="form.id && !others" type="button" class="btn btn-sm tm-delete" :class="{ sure: confirmDelete }" @click="removeJob"><AppIcon name="trash" /> {{ confirmDelete ? p.sure : p.delete }}</button>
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
.jb { display: grid; gap: 12px; }
.jb .btn .ico { width: 16px; height: 16px; }
.jb-claude { padding: 14px 16px; border-radius: 16px; background: var(--surface); border: 1px solid var(--line); font-size: .9rem; color: var(--ink-2); }
.jb-claude summary { display: flex; align-items: center; gap: 8px; min-height: 28px; cursor: pointer; font-weight: 800; color: var(--accent); }
.jb-claude summary .ico { width: 18px; height: 18px; }
.jb-claude > p { margin-top: 10px; line-height: 1.5; }
.jb-claude ol { margin: 10px 0 0 20px; display: grid; gap: 4px; line-height: 1.45; }
.jb-prompt { margin-top: 12px; padding: 12px 14px; border-radius: 14px; background: var(--bg); border: 1px dashed var(--line-2); }
.jb-prompt b { font-size: .82rem; }
.jb-prompt p { margin-top: 6px; font-family: ui-monospace, monospace; font-size: .8rem; line-height: 1.5; white-space: pre-wrap; }
.jb-prompt-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.jb-search { width: 100%; }
.jb-filters { display: flex; flex-wrap: wrap; gap: 6px; }
.jb-filters button {
  display: inline-flex; align-items: center; gap: 6px; min-height: 36px; padding: 0 12px; border-radius: 999px; cursor: pointer;
  border: 1px solid var(--line-2); background: none; color: var(--ink-2); font-weight: 700; font-size: .82rem;
}
.jb-filters button small { color: var(--muted); font-weight: 800; font-variant-numeric: tabular-nums; }
.jb-filters button.on { background: var(--ink); border-color: var(--ink); color: #fff; }
.jb-filters button.on small { color: rgba(255, 255, 255, .7); }
.tp.dark .jb-filters button.on { background: var(--solid); border-color: var(--solid); }
.jb-filters-gap { flex: 1; }
.jb-table-wrap { overflow-x: auto; border-radius: 16px; border: 1px solid var(--line); background: var(--surface); }
.jb-table { width: 100%; border-collapse: collapse; font-size: .88rem; }
.jb-table th {
  position: sticky; top: 0; padding: 10px 12px; text-align: left; white-space: nowrap; background: var(--bg-2);
  color: var(--muted); font-size: .74rem; font-weight: 800; text-transform: uppercase; letter-spacing: .04em;
}
.jb-sort { display: inline-flex; gap: 4px; padding: 0; border: 0; background: none; cursor: pointer; color: inherit; font: inherit; text-transform: inherit; letter-spacing: inherit; }
.jb-sort.on { color: var(--ink); }
.jb-table td { padding: 8px 12px; border-top: 1px solid var(--line); vertical-align: middle; }
.jb-table tbody tr { cursor: pointer; transition: background .15s; }
.jb-table tbody tr:hover { background: var(--bg); }
.jb-table tr.rejected td:not(:nth-child(6)) { opacity: .55; }
.jb-company { white-space: nowrap; }
.jb-company b { font-weight: 800; }
.jb-claude-mark { width: 15px; height: 15px; margin-left: 6px; vertical-align: -2px; color: var(--accent); }
.jb-position { min-width: 180px; }
.jb-num { white-space: nowrap; font-variant-numeric: tabular-nums; }
.jb-muted { color: var(--muted); font-weight: 600; white-space: nowrap; }
.jb-chip { padding: 3px 9px; border-radius: 999px; background: var(--bg-2); font-weight: 700; font-size: .76rem; white-space: nowrap; }
.jb-status {
  min-height: 32px; padding: 0 8px; border-radius: 999px; border: 0; cursor: pointer; font: inherit; font-weight: 800; font-size: .78rem;
  background: rgba(91, 75, 255, .12); color: var(--accent);
}
.jb-status[data-s="found"] { background: var(--bg-2); color: var(--ink-2); }
.jb-status[data-s="interview"] { background: rgba(245, 158, 11, .16); color: #C27803; }
.jb-status[data-s="offer"] { background: rgba(25, 195, 166, .16); color: #0E9F85; }
.jb-status[data-s="rejected"] { background: rgba(229, 72, 77, .12); color: #E5484D; }
.jb-dup { padding: 10px 12px; border-radius: 14px; background: rgba(245, 158, 11, .12); color: var(--ink-2); font-size: .86rem; }
.jb-dup ul { margin: 6px 0 8px 18px; list-style: disc; }
.jb-salary { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.5fr); }
.jb-pair { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
.jb-pair select { padding-inline: 12px 6px; }
.jb-cvs { padding: 14px 16px; border-radius: 16px; background: var(--surface); border: 1px solid var(--line); }
.jb-cvs-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.jb-cvs-head h2 { display: flex; align-items: center; gap: 8px; font-size: 1rem; }
.jb-cvs-head h2 .ico { width: 18px; height: 18px; color: var(--accent); }
.jb-cvs-empty { margin-top: 8px; color: var(--muted); font-size: .88rem; font-weight: 600; }
.jb-cv-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 8px; margin-top: 12px; }
.jb-cv { display: grid; gap: 8px; padding: 12px; border-radius: 14px; background: var(--bg); border: 1px solid var(--line); transition: border-color .15s; }
.jb-cv.on { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(91, 75, 255, .12); }
.jb-cv-pick { display: grid; gap: 2px; padding: 0; border: 0; background: none; text-align: left; cursor: pointer; color: inherit; font: inherit; min-width: 0; }
.jb-cv-name { display: flex; align-items: center; gap: 6px; font-weight: 800; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.jb-cv-best { flex: none; padding: 2px 7px; border-radius: 999px; background: rgba(25, 195, 166, .16); color: #0E9F85; font-size: .7rem; font-weight: 800; }
.jb-cv-pick small { color: var(--muted); font-weight: 600; font-size: .76rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.jb-cv-rename .tp-input { width: 100%; }
.jb-cv-stats { display: flex; flex-wrap: wrap; gap: 4px 12px; color: var(--ink-2); font-size: .8rem; font-weight: 600; }
.jb-cv-stats b { font-weight: 800; font-variant-numeric: tabular-nums; }
.jb-cv-stats em { margin-left: 4px; font-style: normal; font-weight: 800; color: var(--accent); }
.jb-cv-actions { display: flex; align-items: center; gap: 4px; }
.jb-cv-actions .tm-delete { margin-left: auto; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
/* Whose job search + sharing */
.jb-owners { display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none; }
.jb-owners button {
  flex: none; display: inline-flex; align-items: center; gap: 6px; min-height: 38px; padding: 0 14px; border-radius: 12px; cursor: pointer;
  border: 1px solid var(--line-2); background: var(--surface); color: var(--ink-2); font: inherit; font-weight: 800; font-size: .86rem;
}
.jb-owners button .ico { width: 16px; height: 16px; }
.jb-owners button.on { border-color: var(--accent); background: var(--accent); color: #fff; }
.jb-readonly { display: flex; align-items: center; gap: 8px; padding: 10px 14px; border-radius: 14px; background: rgba(91, 75, 255, .1); color: var(--ink-2); font-size: .88rem; font-weight: 700; }
.jb-readonly .ico { flex: none; width: 16px; height: 16px; color: var(--accent); }
.jb-share summary small { margin-left: auto; color: var(--muted); font-weight: 700; font-size: .8rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.jb-share-list { display: grid; gap: 8px; margin-top: 10px; }
.jb-share-list li { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; }
.jb-share-list small { color: var(--muted); font-weight: 600; }
.jb-share-list b { min-width: 90px; color: var(--ink); }
.jb-levels { display: inline-flex; flex-wrap: wrap; gap: 4px; padding: 3px; border-radius: 12px; background: var(--bg); border: 1px solid var(--line); }
.jb-levels button { min-height: 32px; padding: 0 12px; border: 0; border-radius: 9px; background: none; color: var(--ink-2); font: inherit; font-size: .82rem; font-weight: 700; cursor: pointer; }
.jb-levels button.on { background: var(--accent); color: #fff; }
.jb-readonly.help { background: rgba(25, 195, 166, .12); }
.jb-readonly.help .ico { color: #0E9F85; }
.jb-by { flex: none; margin-left: 6px; padding: 1px 7px; border-radius: 999px; background: rgba(25, 195, 166, .14); color: #0E9F85; font-size: .7rem; font-weight: 800; white-space: nowrap; }
.jb-fieldset { min-width: 0; margin: 0; padding: 0; border: 0; }
.jb-fieldset:disabled input, .jb-fieldset:disabled select, .jb-fieldset:disabled textarea { opacity: 1; color: var(--ink); cursor: default; }
/* Cards: shown instead of the table on narrow screens */
.jb-cards { display: none; gap: 8px; }
.jb-card { display: grid; gap: 10px; padding: 12px 14px; border-radius: 16px; background: var(--surface); border: 1px solid var(--line); }
.jb-card.rejected .jb-card-main { opacity: .55; }
.jb-card-main { display: grid; gap: 4px; min-width: 0; padding: 0; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.jb-card-top { display: flex; align-items: center; gap: 6px; min-width: 0; }
.jb-card-top b { font-weight: 800; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.jb-card-top .jb-claude-mark { flex: none; margin-left: 0; }
.jb-card-top small { margin-left: auto; flex: none; color: var(--muted); font-weight: 700; font-variant-numeric: tabular-nums; }
.jb-card-pos { color: var(--ink-2); font-size: .9rem; line-height: 1.35; overflow-wrap: anywhere; }
.jb-card-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; color: var(--muted); font-size: .8rem; font-weight: 600; }
.jb-card-cv { display: inline-flex; align-items: center; gap: 4px; min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.jb-card-cv .ico { flex: none; width: 13px; height: 13px; }
.jb-card-actions { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
span.jb-status { display: inline-flex; align-items: center; padding: 0 12px; cursor: default; }
@media (max-width: 900px) {
  .jb-cards { display: grid; }
  .jb-table-wrap { display: none; }
  .jb-cv-list { grid-template-columns: repeat(auto-fill, minmax(min(240px, 100%), 1fr)); }
}
@media (max-width: 640px) {
  .jb-filters { flex-wrap: nowrap; overflow-x: auto; margin-inline: -16px; padding-inline: 16px; scrollbar-width: none; }
  .jb-filters button { flex: none; }
  .jb-filters-gap { flex: none; width: 8px; }
  .jb-salary { grid-template-columns: 1fr; }
  .jb-cvs { padding: 12px; }
  .jb-cvs-head { flex-wrap: wrap; }
  .jb-share summary small { display: none; }
}
</style>
