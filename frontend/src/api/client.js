import axios from 'axios'

const api = axios.create({ baseURL: '/api', timeout: 30000 })

// 账号
export const listAccounts = () => api.get('/accounts').then((r) => r.data)
export const createAccount = (data) => api.post('/accounts', data).then((r) => r.data)
// 账户保存通常很快；批量过大时单独给导入留余量，不改变其他接口的 30 秒配置。
export const batchImportAccounts = (accounts) => api.post('/accounts/batch-import', { accounts }, { timeout: 90000 }).then((r) => r.data)
export const updateAccount = (id, data) => api.put(`/accounts/${id}`, data).then((r) => r.data)
export const deleteAccount = (id) => api.delete(`/accounts/${id}`).then((r) => r.data)
export const bindProxy = (id, proxy_id) => api.post(`/accounts/${id}/bind-proxy`, { proxy_id }).then((r) => r.data)
export const redetectAccount = (id) => api.post(`/accounts/${id}/redetect`).then((r) => r.data)

// 代理
export const listProxies = () => api.get('/proxies').then((r) => r.data)
export const createProxy = (data) => api.post('/proxies', data).then((r) => r.data)
export const deleteProxy = (id) => api.delete(`/proxies/${id}`).then((r) => r.data)
export const updateProxy = (id, data) => api.put(`/proxies/${id}`, data).then((r) => r.data)
export const testAllProxies = () => api.post('/proxies/test-all').then((r) => r.data)

// 账户摘要
export const getAccountSummary = () => api.get('/account-summary').then((r) => r.data)
// 区域订阅（升级账户）
export const listRegionSubscriptions = (accountId) => api.get(`/accounts/${accountId}/region-subscriptions`).then((r) => r.data)
export const subscribeRegion = (accountId, region) => api.post(`/accounts/${accountId}/region-subscriptions`, { region }).then((r) => r.data)
// 批量订阅区域：多个账号一次订阅同一个新区域（扩区）
export const batchSubscribeRegions = (accountIds, regionName) => api.post('/region-subscriptions/batch-subscribe', { account_ids: accountIds, region_name: regionName }).then((r) => r.data)
export const listOciRegions = () => api.get('/oci-regions').then((r) => r.data)

// 存活检查
export const checkAccount = (id) => api.post(`/health/check/${id}`).then((r) => r.data)
export const checkAllAccounts = () => api.post('/health/check-all').then((r) => r.data)

// 实例
export const listInstances = (params) => api.get('/instances', { params }).then((r) => r.data)
export const editInstance = (accountId, instanceId, data) =>
  api.put(`/instances/${accountId}/${encodeURIComponent(instanceId)}`, data).then((r) => r.data)
export const getBootVolume = (accountId, instanceId) =>
  api.get(`/instances/${accountId}/${encodeURIComponent(instanceId)}/boot-volume`).then((r) => r.data)

// 批量任务
export const createBatch = (data) => api.post('/batch', data).then((r) => r.data)
export const listBatchTasks = () => api.get('/batch').then((r) => r.data)
export const getBatchTask = (id) => api.get(`/batch/${id}`).then((r) => r.data)

// 换 IP
export const changeIp = (data) => api.post('/network/change-ip', data).then((r) => r.data)
export const getTerminalInfo = (accountId, instanceId) => api.get(`/terminal/info/${accountId}/${instanceId}`).then((r) => r.data)
export const openAllPorts = (data) => api.post('/network/open-all-ports', data).then((r) => r.data)

// Cloudflare
export const listCfTokens = () => api.get('/cloudflare/tokens').then((r) => r.data)
export const createCfToken = (data) => api.post('/cloudflare/tokens', data).then((r) => r.data)
export const deleteCfToken = (id) => api.delete(`/cloudflare/tokens/${id}`).then((r) => r.data)
export const listBindings = () => api.get('/cloudflare/bindings').then((r) => r.data)
export const createBinding = (data) => api.post('/cloudflare/bindings', data).then((r) => r.data)
export const deleteBinding = (id) => api.delete(`/cloudflare/bindings/${id}`).then((r) => r.data)
export const syncBinding = (id) => api.post(`/cloudflare/bindings/${id}/sync`).then((r) => r.data)
export const cfCheck = () => api.get('/cloudflare/check').then((r) => r.data)
export const cfSyncAll = () => api.post('/cloudflare/sync-all').then((r) => r.data)

// Cloudflare DNS 记录管理
export const cfListZones = (tokenId) => api.get('/cloudflare/zones', { params: { token_id: tokenId } }).then((r) => r.data)
export const cfListRecords = (zoneId, tokenId, type = '') => api.get(`/cloudflare/zones/${zoneId}/records`, { params: { token_id: tokenId, record_type: type } }).then((r) => r.data)
export const cfCreateRecord = (zoneId, data) => api.post(`/cloudflare/zones/${zoneId}/records`, data).then((r) => r.data)
export const cfUpdateRecord = (recordId, data) => api.put(`/cloudflare/records/${recordId}`, data).then((r) => r.data)
export const cfDeleteRecord = (recordId, tokenId, zoneId) => api.delete(`/cloudflare/records/${recordId}`, { params: { token_id: tokenId, zone_id: zoneId } }).then((r) => r.data)
export const cfToggleProxy = (recordId, data) => api.post(`/cloudflare/records/${recordId}/proxy`, data).then((r) => r.data)
export const cfBatchProxy = (data) => api.post('/cloudflare/records/batch-proxy', data).then((r) => r.data)
export const cfBatchDeleteRecords = (zoneId, data) => api.post(`/cloudflare/zones/${zoneId}/records/batch-delete`, data).then((r) => r.data)

// 开机任务
export const listSnipeTasks = () => api.get('/sniper').then((r) => r.data)
export const createSnipeTask = (data) => api.post('/sniper', data).then((r) => r.data)
// 批量创建开机任务：同一配置应用到多个账号
export const batchCreateSnipeTasks = (data) => api.post('/sniper/batch-create', data).then((r) => r.data)
export const updateSnipeTask = (id, data) => api.put(`/sniper/${id}`, data).then((r) => r.data)
export const startSnipeTask = (id) => api.post(`/sniper/${id}/start`).then((r) => r.data)
export const pauseSnipeTask = (id) => api.post(`/sniper/${id}/pause`).then((r) => r.data)
export const deleteSnipeTask = (id) => api.delete(`/sniper/${id}`).then((r) => r.data)
export const getSnipeLogs = (id, params) => api.get(`/sniper/${id}/logs`, { params }).then((r) => r.data)
export const getSnipeTemplates = () => api.get('/sniper/templates').then((r) => r.data)
export const getSnipeInstances = (id) => api.get(`/sniper/${id}/instances`).then((r) => r.data)
export const removeSnipeInstance = (id, ocid) => api.post(`/sniper/${id}/remove-instance`, { instance_ocid: ocid }).then((r) => r.data)

// OCI 选项查询（开机/批量创建表单级联下拉：可用域、平台镜像、子网、compartment）
export const getOciAvailabilityDomains = (params) =>
  api.get('/oci-options/availability-domains', { params }).then((r) => r.data)
export const getOciImages = (params) =>
  api.get('/oci-options/images', { params }).then((r) => r.data)
export const getOciSubnets = (params) =>
  api.get('/oci-options/subnets', { params }).then((r) => r.data)
export const getOciCompartments = (params) =>
  api.get('/oci-options/compartments', { params }).then((r) => r.data)

// 系统设置
export const getSettings = () => api.get('/settings').then((r) => r.data)
export const updateSettings = (data) => api.put('/settings', data).then((r) => r.data)
export const testTelegram = () => api.post('/settings/test-telegram').then((r) => r.data)

// 系统日志
export const listSystemLogs = () => api.get('/system-logs').then((r) => r.data)
export const getSystemLog = (name, lines = 200) => api.get(`/system-logs/${name}`, { params: { lines } }).then((r) => r.data)
export const getMergedSystemLog = (lines = 500) => api.get('/system-logs/merged', { params: { lines } }).then((r) => r.data)

// 鉴权
export const authStatus = () => api.get('/auth/status').then((r) => r.data)
export const login = (data) => api.post('/auth/login', data).then((r) => r.data)
export const initAdmin = (data) => api.post('/auth/init', data).then((r) => r.data)
export const getMe = () => api.get('/auth/me').then((r) => r.data)
export const changePassword = (data) => api.post('/auth/change-password', data).then((r) => r.data)
export const totpSetup = () => api.post('/auth/totp/setup').then((r) => r.data)
export const totpEnable = (code) => api.post('/auth/totp/enable', { totp_code: code }).then((r) => r.data)
export const totpDisable = (password) => api.post('/auth/totp/disable', { password }).then((r) => r.data)


// Azure 账号管理
export const listAzureAccounts = () => api.get('/azure').then((r) => r.data)
export const createAzureAccount = (data) => api.post('/azure', data).then((r) => r.data)
export const updateAzureAccount = (id, data) => api.put(`/azure/${id}`, data).then((r) => r.data)
export const deleteAzureAccount = (id) => api.delete(`/azure/${id}`).then((r) => r.data)
export const refreshAzureAccount = (id) => api.post(`/azure/${id}/refresh`, null, { timeout: 90000 }).then((r) => r.data)
export const refreshAllAzureAccounts = () => api.post('/azure/refresh-all', null, { timeout: 300000 }).then((r) => r.data)
export const batchImportAzureAccounts = (accounts) => api.post('/azure/batch-import', { accounts }).then((r) => r.data)

// 请求拦截器：自动带上 JWT
api.interceptors.request.use((cfg) => {
  const t = localStorage.getItem('oci_token')
  if (t) cfg.headers.Authorization = `Bearer ${t}`
  return cfg
})

// 401 → 清掉 token 回登录页（登录页本身除外，避免循环跳转）
api.interceptors.response.use(
  (r) => r,
  (err) => {
    if (err.response && err.response.status === 401 && !window.location.pathname.startsWith('/login')) {
      localStorage.removeItem('oci_token')
      localStorage.removeItem('oci_user')
      window.location.href = '/login'
    }
    return Promise.reject(err)
  }
)
