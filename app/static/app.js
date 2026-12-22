const authView = document.querySelector("#auth-view");
const dashboardView = document.querySelector("#dashboard-view");
const authForm = document.querySelector("#auth-form");
const message = document.querySelector("#auth-message");
const loginTab = document.querySelector("#login-tab");
const registerTab = document.querySelector("#register-tab");
const passwordInput = document.querySelector("#password");
const tokenKey = "logidata_access_token";
let currentUser;
let isRegisterMode = false;
let dataRows = [];
let myRequestRows = [];
let ownerRequestRows = [];
let userRows = [];

function showToast(text, type = "success") {
  const toast = document.createElement("div");
  const toastTypes = {
    success: { icon: "✓", label: "Успешно" },
    error: { icon: "!", label: "Ошибка" },
    warning: { icon: "!", label: "Внимание" },
    info: { icon: "i", label: "Информация" },
  };
  const toastType = toastTypes[type] ? type : "info";
  toast.className = `toast ${toastType}`;
  toast.setAttribute("role", type === "error" ? "alert" : "status");
  const icon = document.createElement("span");
  icon.className = "toast-icon";
  icon.setAttribute("aria-hidden", "true");
  icon.textContent = toastTypes[toastType].icon;
  const content = document.createElement("div");
  content.className = "toast-content";
  const title = document.createElement("strong");
  title.textContent = toastTypes[toastType].label;
  const messageText = document.createElement("span");
  messageText.textContent = text;
  content.append(title, messageText);
  const closeButton = document.createElement("button");
  closeButton.className = "toast-close";
  closeButton.type = "button";
  closeButton.setAttribute("aria-label", "Закрыть уведомление");
  closeButton.textContent = "×";
  const progress = document.createElement("span");
  progress.className = "toast-progress";
  progress.setAttribute("aria-hidden", "true");
  toast.append(icon, content, closeButton, progress);
  const container = document.querySelector("#toast-container");
  container.append(toast);
  let timeout = window.setTimeout(() => dismissToast(toast), 6000);
  closeButton.addEventListener("click", () => {
    window.clearTimeout(timeout);
    dismissToast(toast);
  });
}

function dismissToast(toast) {
  if (!toast.isConnected) return;
  toast.classList.add("toast-leaving");
  window.setTimeout(() => toast.remove(), 180);
}

function showActionDialog({ title, message: text, confirmText = "Продолжить", inputLabel, destructive = false }) {
  const dialog = document.querySelector("#action-dialog");
  const form = document.querySelector("#action-dialog-form");
  const input = document.querySelector("#action-dialog-input");
  const inputLabelElement = document.querySelector("#action-dialog-input-label");
  document.querySelector("#action-dialog-title").textContent = title;
  document.querySelector("#action-dialog-message").textContent = text;
  document.querySelector("#action-dialog-confirm").textContent = confirmText;
  document.querySelector("#action-dialog-confirm").classList.toggle("danger-button", destructive);
  input.hidden = !inputLabel;
  input.required = Boolean(inputLabel);
  input.value = "";
  input.setCustomValidity("");
  inputLabelElement.hidden = !inputLabel;
  inputLabelElement.textContent = inputLabel || "";

  return new Promise((resolve) => {
    const cancelButton = document.querySelector("#action-dialog-cancel");
    cancelButton.onclick = () => dialog.close("cancel");
    form.onsubmit = (event) => {
      event.preventDefault();
      if (inputLabel && !input.value.trim()) {
        input.setCustomValidity("Заполните это поле.");
        input.reportValidity();
        return;
      }
      input.setCustomValidity("");
      dialog.close("confirm");
    };
    dialog.addEventListener("close", () => {
      form.onsubmit = null;
      cancelButton.onclick = null;
      resolve(dialog.returnValue === "confirm" ? (inputLabel ? input.value.trim() : true) : null);
    }, { once: true });
    dialog.showModal();
    if (inputLabel) input.focus();
  });
}

function showMessage(text, success = false) {
  message.textContent = text;
  message.className = success ? "message success" : "message";
  message.hidden = false;
}

function setMode(registerMode) {
  isRegisterMode = registerMode;
  loginTab.classList.toggle("active", !registerMode);
  registerTab.classList.toggle("active", registerMode);
  loginTab.setAttribute("aria-selected", String(!registerMode));
  registerTab.setAttribute("aria-selected", String(registerMode));
  document.querySelector("#form-title").textContent = registerMode ? "Создайте аккаунт" : "С возвращением";
  document.querySelector("#form-description").textContent = registerMode
    ? "Зарегистрируйтесь, чтобы подать заявку на доступ к данным."
    : "Войдите, чтобы продолжить работу с платформой.";
  document.querySelector("#submit-label").textContent = registerMode ? "Зарегистрироваться" : "Войти в систему";
  passwordInput.autocomplete = registerMode ? "new-password" : "current-password";
  message.hidden = true;
}

async function request(path, options = {}) {
  const isFormData = options.body instanceof FormData;
  const response = await fetch(path, {
    ...options,
    headers: { ...(isFormData ? {} : { "Content-Type": "application/json" }), ...(options.headers || {}) },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.detail || "Не удалось выполнить запрос");
    error.status = response.status;
    throw error;
  }
  return data;
}

function authHeaders() {
  return { Authorization: `Bearer ${localStorage.getItem(tokenKey)}` };
}

function roleName(role) {
  return {
    admin: "Администратор",
    data_owner: "Владелец данных",
    auditor: "Аудитор",
    data_steward: "Специалист по управлению данными",
    storage_admin: "Администратор хранилища",
    user: "Пользователь",
  }[role] || role;
}

function classificationName(classification) {
  return {
    public: "Общедоступные",
    internal: "Внутренние",
    confidential: "Конфиденциальные",
  }[classification] || "Не указана";
}

function requestStatusName(status) {
  return {
    pending: "На рассмотрении",
    approved: "Одобрена",
    rejected: "Отклонена",
    expired: "Доступ истёк",
  }[status] || "Неизвестный статус";
}

function showDashboard(user) {
  currentUser = user;
  authView.hidden = true;
  dashboardView.hidden = false;
  document.querySelector("#account-role").textContent = roleName(user.role);
  const panelRoles = {
    "stats-panel": ["admin", "auditor"],
    "owner-panel": ["admin", "data_owner"],
    "users-panel": ["admin"],
    "audit-panel": ["admin", "auditor"],
    "steward-panel": ["admin", "data_steward"],
    "storage-panel": ["admin", "storage_admin"],
  };
  document.querySelectorAll(".nav-button").forEach((button) => {
    const allowedRoles = panelRoles[button.dataset.panel];
    button.hidden = Boolean(allowedRoles && !allowedRoles.includes(user.role));
  });
  document.querySelectorAll(".panel").forEach((panel) => {
    panel.hidden = panel.id !== "data-panel";
  });
  document.querySelectorAll(".nav-button").forEach((button) => {
    button.classList.toggle("active", button.dataset.panel === "data-panel");
  });
  document.querySelector("#add-data-button").hidden = !["admin", "data_owner"].includes(user.role);
  document.querySelector("#storage-parameters-form").hidden = user.role !== "admin";
  document.querySelector("#inventory-scan-button").hidden = !["admin", "data_steward"].includes(user.role);
  loadDashboard().catch((error) => showToast(`Не удалось загрузить данные кабинета: ${error.message}`, "error"));
}

async function loadDashboard() {
  const mayViewStatistics = ["admin", "auditor"].includes(currentUser.role);
  const [data, requests, statistics] = await Promise.all([
    request("/api/v1/data", { headers: authHeaders() }),
    request("/api/v1/data/requests/mine", { headers: authHeaders() }),
    mayViewStatistics
      ? request("/api/v1/statistics", { headers: authHeaders() })
      : Promise.resolve(null),
  ]);
  document.querySelector("#data-count").textContent = data.filter((item) => item.has_access).length;
  document.querySelector("#request-count").textContent = requests.filter((item) => item.status === "pending").length;
  dataRows = data;
  myRequestRows = requests;
  renderData(dataRows);
  renderRequests(myRequestRows);
  if (statistics) renderStatistics(statistics);
  if (currentUser.role === "admin" || currentUser.role === "data_owner") await renderOwnerRequests();
  if (currentUser.role === "admin") await renderUsers();
  if (["admin", "auditor"].includes(currentUser.role)) await renderAudit();
  if (["admin", "data_steward"].includes(currentUser.role)) await renderSteward();
  if (["admin", "storage_admin"].includes(currentUser.role)) await renderStorage();
}

function renderData(data) {
  const list = document.querySelector("#data-list");
  list.innerHTML = data.length ? data.map((item) => `
    <tr class="data-row" data-type="${escapeHtml(item.data_type)}" data-owner="${item.owner_id}" data-size="${item.size_bytes || 0}"
      data-created="${item.created_at || ""}" data-access="${item.last_accessed_at || ""}">
      <td><strong>${escapeHtml(item.name)}</strong><br><span class="panel-note">${item.has_access ? escapeHtml(item.description || "Описание отсутствует") : "Запросите доступ к содержимому."}</span></td>
      <td>${escapeHtml(item.owner_display_name || "—")}</td><td>${escapeHtml(item.data_type)}</td><td>${formatBytes(item.size_bytes)}</td>
      <td>${formatDate(item.source_created_at)}</td><td>${formatDate(item.created_at)}</td><td>${formatDate(item.modified_at)}</td>
      <td>${formatDate(item.last_accessed_at)}</td>
      <td class="checksum" title="${escapeHtml(item.checksum_sha256 || "")}">${escapeHtml(item.checksum_sha256 || "—")}</td>
      <td><div class="card-actions">${item.has_access
        ? `<button class="secondary-button view-data" data-id="${item.id}">Открыть</button><button class="secondary-button download-data" data-id="${item.id}" data-file-name="${escapeHtml(item.file_name || "")}">Скачать</button>`
        : myRequestRows.some((requestItem) => requestItem.data_id === item.id && requestItem.status === "pending")
          ? `<span class="request-status pending">Заявка отправлена</span>`
          : `<button class="secondary-button request-access" data-id="${item.id}">Запросить доступ</button>`}${(currentUser.role === "admin" || item.is_owner) ? `<button class="secondary-button edit-data" data-id="${item.id}">Изменить</button><button class="secondary-button delete-data" data-id="${item.id}">Удалить</button>` : ""}</div></td>
    </tr>`).join("") : '<tr><td colspan="10" class="panel-note">Данных пока нет.</td></tr>';
  list.querySelectorAll(".request-access").forEach((button) => button.addEventListener("click", () => openRequestForm(button.dataset.id)));
  list.querySelectorAll(".view-data").forEach((button) => button.addEventListener("click", () => viewData(button.dataset.id)));
  list.querySelectorAll(".download-data").forEach((button) => button.addEventListener("click", () => downloadData(button.dataset.id, button.dataset.fileName)));
  list.querySelectorAll(".edit-data").forEach((button) => button.addEventListener("click", () => editData(button.dataset.id, data)));
  list.querySelectorAll(".delete-data").forEach((button) => button.addEventListener("click", async () => {
    const confirmed = await showActionDialog({
      title: "Удалить набор данных?",
      message: "Связанные заявки будут удалены. Это действие нельзя отменить.",
      confirmText: "Удалить",
      destructive: true,
    });
    if (!confirmed) return;
    try {
      await request(`/api/v1/data/${button.dataset.id}`, { method: "DELETE", headers: authHeaders() });
      await loadDashboard();
      showToast("Набор данных удалён.");
    } catch (error) { showToast(error.message, "error"); }
  }));
  applyTableControls("data-list");
}

function formatBytes(bytes = 0) {
  if (!bytes) return "0 Б";
  const units = ["Б", "КБ", "МБ", "ГБ"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / 1024 ** index).toFixed(index ? 1 : 0)} ${units[index]}`;
}

function formatDate(value) {
  return value ? new Date(value).toLocaleString("ru-RU") : "—";
}

function formatDuration(seconds) {
  if (seconds == null) return "—";
  if (seconds < 60) return `${seconds.toFixed(1)} сек.`;
  if (seconds < 3600) return `${(seconds / 60).toFixed(1)} мин.`;
  return `${(seconds / 3600).toFixed(1)} ч.`;
}

function formatStorageImpact(cost, energy) {
  if (cost == null || energy == null) return "стоимость и энергия не настроены";
  return `${cost} ₽/мес · ${energy} кВт·ч/мес`;
}

function renderStatistics(stats) {
  document.querySelector("#statistics-summary").innerHTML = [
    ["Пользователи", stats.users_count],
    ["Наборы данных", stats.data_sets_count],
    ["Объём каталога", formatBytes(stats.total_size_bytes)],
    ["Среднее до первого доступа", formatDuration(stats.average_first_access_seconds)],
  ].map(([label, value]) => `<article class="stat-card"><span class="stat-label">${label}</span><strong>${value}</strong></article>`).join("");
  drawLineChart(
    document.querySelector("#decision-chart"),
    stats.series,
    "average_decision_seconds",
    "сек.",
  );
  drawLineChart(
    document.querySelector("#access-chart"),
    stats.series,
    "average_first_access_seconds",
    "сек.",
  );
  const typeEntries = Object.entries(stats.data_types).map(([name, value]) => ({
    name,
    value: value.size_bytes,
  }));
  drawBarChart(document.querySelector("#type-chart"), typeEntries, formatBytes);
}

function prepareCanvas(canvas) {
  const ratio = window.devicePixelRatio || 1;
  const width = Math.max(canvas.clientWidth, 280);
  const height = 260;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const context = canvas.getContext("2d");
  if (!context) return null;
  context.scale(ratio, ratio);
  context.clearRect(0, 0, width, height);
  context.font = "11px DM Sans, sans-serif";
  context.fillStyle = "#71808e";
  return { context, width, height };
}

function drawBarChart(canvas, entries, formatValue) {
  const chart = prepareCanvas(canvas);
  if (!chart) return;
  const { context, width, height } = chart;
  if (!entries.length) {
    context.fillText("Нет данных для построения", 12, 30);
    return;
  }
  const max = Math.max(...entries.map((entry) => entry.value), 1);
  const slot = (width - 100) / entries.length;
  entries.forEach((entry, index) => {
    const barHeight = (entry.value / max) * (height - 72);
    const x = 70 + index * slot;
    const y = height - 40 - barHeight;
    context.fillStyle = "#18a999";
    context.fillRect(x + 8, y, Math.max(slot - 18, 8), barHeight);
    context.fillStyle = "#40505d";
    context.fillText(entry.name, x + 4, height - 18);
    context.fillText(formatValue(entry.value), x + 4, Math.max(y - 7, 12));
  });
}

function drawLineChart(canvas, series, key, unit) {
  const chart = prepareCanvas(canvas);
  if (!chart) return;
  const { context, width, height } = chart;
  const points = series.filter((item) => item[key] != null);
  if (!points.length) {
    context.fillText("Решённых заявок пока нет", 12, 30);
    return;
  }
  const max = Math.max(...points.map((item) => item[key]), 1);
  const plotWidth = width - 58;
  const plotHeight = height - 54;
  context.strokeStyle = "#e2e8ec";
  context.beginPath();
  context.moveTo(42, 12);
  context.lineTo(42, height - 40);
  context.lineTo(width - 10, height - 40);
  context.stroke();
  context.strokeStyle = "#18a999";
  context.lineWidth = 2;
  context.beginPath();
  points.forEach((item, index) => {
    const x = 44 + (points.length === 1 ? plotWidth / 2 : (index / (points.length - 1)) * plotWidth);
    const y = height - 42 - (item[key] / max) * plotHeight;
    if (index === 0) context.moveTo(x, y); else context.lineTo(x, y);
  });
  context.stroke();
  context.fillStyle = "#71808e";
  context.fillText(`${formatDuration(max)} максимум`, 45, 18);
  const firstDate = points[0].date;
  const lastDate = points[points.length - 1].date;
  context.fillText(firstDate, 42, height - 16);
  context.fillText(`${lastDate} · ${unit}`, Math.max(width - 120, 45), height - 16);
}

async function addData() {
  document.querySelector("#data-form").reset();
  document.querySelector("#data-id").value = "";
  updateFileAccept();
  validateDataFile();
  document.querySelector("#data-form-title").textContent = "Добавить данные";
  document.querySelector("#data-form-panel").hidden = false;
}

async function editData(dataId, data) {
  const item = data.find((entry) => String(entry.id) === String(dataId));
  document.querySelector("#data-id").value = item.id;
  document.querySelector("#data-name").value = item.name;
  document.querySelector("#data-type").value = item.data_type || "other";
  document.querySelector("#data-description").value = item.description || "";
  document.querySelector("#data-content").value = "";
  document.querySelector("#data-file").value = "";
  updateFileAccept();
  validateDataFile();
  document.querySelector("#data-form-title").textContent = "Изменить данные";
  document.querySelector("#data-form-panel").hidden = false;
}

const dataTypeExtensions = {
  csv: [".csv"],
  json: [".json"],
  excel: [".xls", ".xlsx"],
  word: [".doc", ".docx"],
  text: [".txt"],
};
const MAX_UPLOAD_BYTES = 1024 ** 3;

function validateDataFile() {
  const fileInput = document.querySelector("#data-file");
  const selectedFile = fileInput.files[0];
  const dataType = document.querySelector("#data-type").value;
  const allowedExtensions = dataTypeExtensions[dataType];
  const fileExtension = selectedFile?.name.match(/\.[^.]+$/)?.[0].toLowerCase();
  const error = document.querySelector("#data-file-error");
  let errorMessage = "";
  if (selectedFile?.size > MAX_UPLOAD_BYTES) {
    errorMessage = "Размер файла превышает максимально допустимый 1 ГБ (1 073 741 824 байта).";
  } else if (selectedFile && allowedExtensions && !allowedExtensions.includes(fileExtension)) {
    errorMessage = `Для типа «${dataType}» выберите файл с расширением: ${allowedExtensions.join(", ")}.`;
  }
  const isInvalid = Boolean(errorMessage);
  error.textContent = errorMessage;
  error.hidden = !isInvalid;
  fileInput.setCustomValidity(isInvalid ? error.textContent : "");
  return !isInvalid;
}

function updateFileAccept() {
  const type = document.querySelector("#data-type").value;
  const allowedExtensions = dataTypeExtensions[type];
  document.querySelector("#data-file").accept = allowedExtensions
    ? allowedExtensions.join(",")
    : "";
}

document.querySelector("#data-type").addEventListener("change", () => {
  updateFileAccept();
  validateDataFile();
});
document.querySelector("#data-file").addEventListener("change", validateDataFile);

function renderRequests(requests) {
  document.querySelector("#my-requests").innerHTML = requests.length ? requests.map((item) =>
    `<article class="data-card" data-status="${item.status}" data-created="${item.created_at}"><div><h3>${escapeHtml(item.data_name || `Данные #${item.data_id}`)}</h3><p><span class="data-type">${escapeHtml(item.data_type || "other")}</span> · ${escapeHtml(item.reason)}<br>Срок: ${item.status === "approved" && item.access_until ? `до ${formatDate(item.access_until)}` : `${item.requested_duration_minutes} мин. после одобрения`} · Подана: ${formatDate(item.created_at)} · Решение: ${formatDate(item.responded_at)}${item.responded_by_email ? ` (${escapeHtml(item.responded_by_email)})` : ""} · Первый доступ: ${formatDate(item.first_accessed_at)}</p></div><span class="request-status ${item.display_status || item.status}">${requestStatusName(item.display_status || item.status)}</span></article>`
  ).join("") : '<p class="panel-note">Вы ещё не отправляли заявки.</p>';
}

function openRequestForm(dataId) {
  if (myRequestRows.some((item) => item.data_id === Number(dataId) && item.status === "pending")) {
    showToast("Заявка по этому набору уже находится на рассмотрении.", "warning");
    return;
  }
  document.querySelector("#request-data-id").value = dataId;
  document.querySelector("#request-form").reset();
  document.querySelector("#request-data-id").value = dataId;
  document.querySelector("#request-panel").hidden = false;
}

async function viewData(dataId) {
  try {
    const data = await request(`/api/v1/data/${dataId}`, { headers: authHeaders() });
    document.querySelector("#data-view-title").textContent = data.name;
    document.querySelector("#data-view-meta").textContent = `Тип: ${data.data_type || "other"}${data.file_name ? ` · Файл: ${data.file_name}` : ""}`;
    document.querySelector("#data-view-content").textContent = data.content || "Файл доступен для просмотра в формате исходного типа.";
    document.querySelector("#data-view-download").dataset.id = dataId;
    document.querySelector("#data-view-download").dataset.fileName = data.file_name || "";
    document.querySelector("#data-view-panel").hidden = false;
    if (data.file_name && ["csv", "json", "text", "other"].includes(data.data_type)) {
      const fileResponse = await fetch(`/api/v1/data/${dataId}/download`, { headers: authHeaders() });
      if (!fileResponse.ok) throw new Error("Не удалось прочитать файл. Проверьте доступ и повторите попытку.");
      document.querySelector("#data-view-content").textContent = await fileResponse.text();
    }
  } catch (error) { showToast(error.message, "error"); }
}

async function downloadData(dataId, fileName = "") {
  try {
    const response = await fetch(`/api/v1/data/${dataId}/download`, { headers: authHeaders() });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || "Не удалось скачать данные");
    }
    const blob = await response.blob();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    const disposition = response.headers.get("Content-Disposition") || "";
    const serverName = disposition.match(/filename="([^"]+)"/)?.[1];
    link.download = serverName || fileName || `data-${dataId}.txt`;
    link.click();
    URL.revokeObjectURL(link.href);
  } catch (error) { showToast(error.message, "error"); }
}

async function renderOwnerRequests() {
  ownerRequestRows = await request("/api/v1/data/requests/owner", { headers: authHeaders() });
  document.querySelector("#owner-requests").innerHTML = ownerRequestRows.length ? ownerRequestRows.map((item) => {
    const uploader = item.data_owner_email?.split("@")[0] || "—";
    return `<article class="data-card" data-status="${item.status}" data-created="${item.created_at}"><div><h3>${escapeHtml(item.data_name)}</h3><p>Заявитель: ${escapeHtml(item.user_email)} <span class="role-badge">${escapeHtml(roleName(item.user_role || "user"))}</span><br>Загрузил: ${escapeHtml(uploader)}<br><span class="data-type">${escapeHtml(item.data_type || "other")}</span> · ${escapeHtml(item.reason)}<br>${item.status === "approved" && item.access_until ? `Доступ до ${formatDate(item.access_until)}` : `Срок: ${item.requested_duration_minutes} мин. после одобрения`} · подана ${formatDate(item.created_at)} · решена ${formatDate(item.responded_at)}${item.responded_by_email ? ` пользователем ${escapeHtml(item.responded_by_email)}` : ""}</p></div><div class="card-actions">${item.status === "pending" ? `<button class="secondary-button approve-request" data-id="${item.id}">Одобрить</button><button class="secondary-button reject-request" data-id="${item.id}">Отклонить</button>` : `<span class="request-status ${item.status}">${requestStatusName(item.status)}</span>`}</div></article>`;
  }).join("") : '<p class="panel-note">Новых заявок нет.</p>';
  document.querySelectorAll(".approve-request").forEach((button) => button.addEventListener("click", async () => {
    try { await request(`/api/v1/data/requests/${button.dataset.id}/approve`, { method: "POST", headers: authHeaders() }); await loadDashboard(); }
    catch (error) { showToast(error.message, "error"); }
  }));
  document.querySelectorAll(".reject-request").forEach((button) => button.addEventListener("click", async () => {
    const reason = await showActionDialog({
      title: "Отклонить заявку",
      message: "Укажите причину отказа, она будет показана заявителю.",
      inputLabel: "Причина отказа",
      confirmText: "Отклонить",
      destructive: true,
    });
    if (!reason) return;
    try { await request(`/api/v1/data/requests/${button.dataset.id}/reject?rejection_reason=${encodeURIComponent(reason)}`, { method: "POST", headers: authHeaders() }); await loadDashboard(); }
    catch (error) { showToast(error.message, "error"); }
  }));
}

async function renderUsers() {
  userRows = await request("/api/v1/users", { headers: authHeaders() });
  document.querySelector("#users-list").innerHTML = userRows.map((user) =>
    `<article class="data-card" data-status="${user.is_active ? "active" : "blocked"}" data-role="${user.role}"><div><h3>${escapeHtml(user.email)}</h3><p>${user.is_active ? "Активен" : "Заблокирован"} · ${roleName(user.role)}</p></div><div class="card-actions"><select class="role-select" data-id="${user.id}" aria-label="Роль пользователя ${escapeHtml(user.email)}" ${user.id === currentUser.id ? "disabled" : ""}><option value="user" ${user.role === "user" ? "selected" : ""}>Пользователь</option><option value="data_owner" ${user.role === "data_owner" ? "selected" : ""}>Владелец данных</option><option value="auditor" ${user.role === "auditor" ? "selected" : ""}>Аудитор</option><option value="data_steward" ${user.role === "data_steward" ? "selected" : ""}>Специалист по управлению данными</option><option value="storage_admin" ${user.role === "storage_admin" ? "selected" : ""}>Администратор хранилища</option><option value="admin" ${user.role === "admin" ? "selected" : ""}>Администратор</option></select><button class="secondary-button status-button" data-id="${user.id}" data-active="${user.is_active}" ${user.id === currentUser.id ? "disabled" : ""}>${user.is_active ? "Заблокировать" : "Разблокировать"}</button>${user.id === currentUser.id ? "" : `<button class="secondary-button delete-user-button" data-id="${user.id}">Удалить</button>`}</div></article>`
  ).join("");
  document.querySelectorAll(".role-select").forEach((select) => select.addEventListener("change", async () => {
    try {
      await request(`/api/v1/users/${select.dataset.id}/role`, { method: "PATCH", headers: authHeaders(), body: JSON.stringify({ role: select.value }) });
    } catch (error) {
      showToast(error.message, "error");
      await renderUsers();
    }
  }));
  document.querySelectorAll(".status-button").forEach((button) => button.addEventListener("click", async () => {
    try {
      await request(`/api/v1/users/${button.dataset.id}/status?is_active=${button.dataset.active !== "true"}`, { method: "PATCH", headers: authHeaders() });
      await renderUsers();
    } catch (error) { showToast(error.message, "error"); }
  }));
  document.querySelectorAll(".delete-user-button").forEach((button) => button.addEventListener("click", async () => {
    const target = userRows.find((user) => String(user.id) === button.dataset.id);
    if (!target) return;
    const confirmed = await showActionDialog({
      title: "Удалить пользователя?",
      message: `Учётная запись ${target.email} будет удалена. Наборы данных и резервные копии пользователя должны быть обработаны заранее.`,
      confirmText: "Удалить",
      destructive: true,
    });
    if (!confirmed) return;
    try {
      await request(`/api/v1/users/${target.id}`, { method: "DELETE", headers: authHeaders() });
      await renderUsers();
      showToast("Пользователь удалён.");
    } catch (error) {
      showToast(error.message, "error");
    }
  }));
  applyTableControls("users-list");
}

document.querySelector("#add-user-button").addEventListener("click", () => {
  document.querySelector("#user-create-form").reset();
  document.querySelector("#user-create-panel").hidden = false;
});

document.querySelector("#user-create-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const submitButton = form.querySelector('button[type="submit"]');
  submitButton.disabled = true;
  try {
    await request("/api/v1/users", {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify({
        email: document.querySelector("#new-user-email").value,
        password: document.querySelector("#new-user-password").value,
        role: document.querySelector("#new-user-role").value,
      }),
    });
    document.querySelector("#user-create-panel").hidden = true;
    await renderUsers();
    showToast("Пользователь создан.");
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    submitButton.disabled = false;
  }
});

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" })[char]);
}

const auditActionLabels = {
  data_created: "Создание набора данных",
  data_updated: "Изменение набора данных",
  data_viewed: "Просмотр данных",
  data_downloaded: "Скачивание данных",
  access_requested: "Запрос доступа",
  access_granted: "Предоставление доступа",
  access_rejected: "Отклонение запроса",
  access_expired: "Истечение доступа",
  data_archived: "Архивация данных",
  data_deleted: "Удаление данных",
  backup_created: "Создание резервной копии",
  backup_verified: "Проверка резервной копии",
  backup_restored: "Восстановление резервной копии",
  quality_checked: "Проверка качества",
  duplicate_confirmed: "Подтверждение дубликата",
  retention_updated: "Изменение правил хранения",
  user_created: "Создание пользователя",
  user_deleted: "Удаление пользователя",
};

function auditActionName(action) {
  return auditActionLabels[action] || action;
}

async function renderAudit() {
  const events = await request("/api/v1/audit", { headers: authHeaders() });
  document.querySelector("#audit-list").innerHTML = events.length ? events.map((event) =>
    `<article class="data-card" data-action="${escapeHtml(event.action)}"><div><h3>${escapeHtml(auditActionName(event.action))}</h3><p>${escapeHtml(event.actor_email)} · ${escapeHtml(event.data_name || "Системное действие")}<br>${escapeHtml(event.details)}</p></div><time>${new Date(event.created_at).toLocaleString("ru-RU")}</time></article>`
  ).join("") : '<p class="panel-note">Событий пока нет.</p>';
  const ecology = await request("/api/v1/audit/ecology", { headers: authHeaders() });
  document.querySelector("#ecology-storage").textContent = formatBytes(ecology.data_bytes);
  document.querySelector("#ecology-details").textContent =
    `Наборы: ${ecology.data_sets} · Резервные копии: ${formatBytes(ecology.backup_bytes)} · Итого: ${formatBytes(ecology.total_bytes)} · ` +
    `Стоимость: ${ecology.estimated_monthly_cost_rub == null ? "не настроена" : `${ecology.estimated_monthly_cost_rub} ₽/мес`} · ` +
    `Энергия: ${ecology.estimated_monthly_energy_kwh == null ? "не настроена" : `${ecology.estimated_monthly_energy_kwh} кВт·ч/мес`} · ` +
    `Дубли: ${formatBytes(ecology.duplicate_bytes)} (${formatStorageImpact(ecology.duplicate_monthly_cost_rub, ecology.duplicate_monthly_energy_kwh)}) · ` +
    `Неактуальные: ${formatBytes(ecology.inactive_bytes)} (${formatStorageImpact(ecology.inactive_monthly_cost_rub, ecology.inactive_monthly_energy_kwh)})`;
}

async function renderSteward() {
  const data = await request("/api/v1/data", {
    headers: authHeaders()
  });

  const allowedClassifications = [
    "public",
    "internal",
    "confidential"
  ];

  document.querySelector("#steward-list").innerHTML =
    data.length ? data.map((item) => {

      const classification = allowedClassifications.includes(
        item.classification
      )
        ? item.classification
        : "internal";

      return `
        <article class="data-card"
          data-classification="${escapeHtml(classification)}">

          <div>
            <h3>${escapeHtml(item.name)}</h3>

            <p>
              ${classificationName(classification)}
              · Хранение: ${item.retention_days || "не задано"} дн.
              · Архив: ${item.archive_after_days || "не задано"} дн.
            </p>
          </div>

          <div class="card-actions">
            <button class="secondary-button retention-button"
              data-id="${item.id}">
              Правила хранения
            </button>

            <button class="secondary-button quality-button"
              data-id="${item.id}">
              Проверка качества
            </button>

            <button class="secondary-button archive-button"
              data-id="${item.id}">
              В архив
            </button>
          </div>

        </article>
      `;
    }).join("")
    : '<p class="panel-note">Наборов данных нет.</p>';

  document.querySelectorAll(".retention-button").forEach(
    (button) => button.addEventListener(
      "click",
      () => openRetention(button.dataset.id, data)
    )
  );

  document.querySelectorAll(".quality-button").forEach(
    (button) => button.addEventListener("click", async () => {

      const result = await showActionDialog({
        title: "Результат проверки качества",
        message: "Добавьте краткое описание результата проверки.",
        inputLabel: "Результат проверки",
        confirmText: "Сохранить",
      });

      if (!result) return;

      const duplicate = Boolean(await showActionDialog({
        title: "Подтверждение дубликата",
        message: "Отметить набор данных как подтверждённый дубликат?",
        confirmText: "Подтвердить",
      }));

      try {
        await request(
          `/api/v1/data/${button.dataset.id}/quality-check`,
          {
            method: "POST",
            headers: authHeaders(),
            body: JSON.stringify({
              duplicate_confirmed: duplicate,
              result
            })
          }
        );

        await renderSteward();
        showToast("Результат проверки сохранён.");

      } catch (error) {
        showToast(error.message, "error");
      }
    })
  );

  document.querySelectorAll(".archive-button").forEach(
    (button) => button.addEventListener("click", async () => {

      try {
        await request(
          `/api/v1/data/${button.dataset.id}/archive`,
          {
            method: "POST",
            headers: authHeaders()
          }
        );

        await renderSteward();
        showToast("Набор данных архивирован.");

      } catch (error) {
        showToast(error.message, "error");
      }
    })
  );

  await renderRedundancy();
}

async function renderRedundancy() {
  const report = await request("/api/v1/data/analysis/redundancy?inactive_days=90", { headers: authHeaders() });
  const summary = document.querySelector("#redundancy-summary");
  summary.textContent = `Полные дубликаты: ${report.duplicate_groups.length} групп, потенциально высвобождаемый объём ${formatBytes(report.duplicate_bytes)}. Версии: ${report.version_groups.length} групп. Неактивны 90+ дней: ${report.inactive_candidates.length} объектов, ${formatBytes(report.inactive_bytes)}. Кандидаты требуют проверки перед удалением.`;
  const rows = [
    ...report.duplicate_groups.map((group) => ({
      title: "Полные дубликаты",
      reason: `Совпадение SHA-256 ${group.checksum_sha256}`,
      candidates: group.data_sets,
      bytes: group.reclaimable_bytes,
    })),
    ...report.version_groups.map((group) => ({
      title: "Возможные версии",
      reason: `Похожие имена: ${group.normalized_name}`,
      candidates: group.data_sets,
      bytes: 0,
    })),
    ...report.inactive_candidates.map((item) => ({
      title: "Давно не использовался",
      reason: "Нет обращений за последние 90 дней",
      candidates: [item],
      bytes: item.size_bytes,
    })),
  ];
  document.querySelector("#redundancy-list").innerHTML = rows.length ? rows.map((row) =>
    `<article class="data-card"><div><h3>${escapeHtml(row.title)} · ${formatBytes(row.bytes)}</h3><p>${escapeHtml(row.reason)}<br>${row.candidates.map((item) => `${escapeHtml(item.name)} (#${item.id}, ${formatBytes(item.size_bytes)})`).join("<br>")}</p></div></article>`
  ).join("") : '<p class="panel-note">Кандидатов не обнаружено.</p>';
}

function openRetention(dataId, data) {
  const item = data.find((entry) => String(entry.id) === String(dataId));
  document.querySelector("#retention-data-id").value = dataId;
  document.querySelector("#retention-classification").value = item.classification || "internal";
  document.querySelector("#retention-days").value = item.retention_days || 365;
  document.querySelector("#archive-days").value = item.archive_after_days || 180;
  document.querySelector("#retention-panel").hidden = false;
}

async function renderStorage() {
  const backups = await request("/api/v1/backups", { headers: authHeaders() });
  document.querySelector("#backup-list").innerHTML = backups.length ? backups.map((backup) =>
    `<article class="data-card"><div><h3>${escapeHtml(backup.file_name)}</h3><p>${escapeHtml(backup.backup_type)} · ${escapeHtml(backup.status)} · ${(backup.size_bytes / 1024).toFixed(1)} КБ<br><small>${escapeHtml(backup.checksum)}</small></p></div><div class="card-actions"><button class="secondary-button verify-backup" data-id="${backup.id}">Проверить целостность</button><button class="secondary-button restore-backup" data-id="${backup.id}">Восстановить</button></div></article>`
  ).join("") : '<p class="panel-note">Резервных копий пока нет.</p>';
  document.querySelectorAll(".verify-backup").forEach((button) => button.addEventListener("click", async () => {
    try { await request(`/api/v1/backups/${button.dataset.id}/verify`, { method: "POST", headers: authHeaders() }); await renderStorage(); showToast("Резервная копия проверена."); } catch (error) { showToast(error.message, "error"); }
  }));
  document.querySelectorAll(".restore-backup").forEach((button) => button.addEventListener("click", async () => {
    const confirmed = await showActionDialog({
      title: "Восстановить данные?",
      message: "Текущие данные будут заменены содержимым выбранной резервной копии.",
      confirmText: "Восстановить",
      destructive: true,
    });
    if (!confirmed) return;
    try { await request(`/api/v1/backups/${button.dataset.id}/restore`, { method: "POST", headers: authHeaders() }); await renderStorage(); showToast("Данные восстановлены."); } catch (error) { showToast(error.message, "error"); }
  }));
  const ecology = await request("/api/v1/audit/ecology", { headers: authHeaders() });
  document.querySelector("#storage-summary").innerHTML = [
    ["Каталог", formatBytes(ecology.data_bytes)],
    ["Резервные копии", formatBytes(ecology.backup_bytes)],
    ["Стоимость / мес.", ecology.estimated_monthly_cost_rub == null ? "Не задана" : `${ecology.estimated_monthly_cost_rub} ₽`],
    ["Энергия / мес.", ecology.estimated_monthly_energy_kwh == null ? "Не задана" : `${ecology.estimated_monthly_energy_kwh} кВт·ч`],
  ].map(([label, value]) => `<article class="stat-card"><span class="stat-label">${label}</span><strong>${value}</strong></article>`).join("");
  const parameters = await request("/api/v1/settings/storage", { headers: authHeaders() });
  document.querySelector("#storage-cost-rate").value = parameters.cost_rub_per_gib_month ?? "";
  document.querySelector("#storage-energy-rate").value = parameters.energy_kwh_per_tib_month ?? "";
  document.querySelector("#storage-source").value = parameters.source || "";
  const data = await request("/api/v1/data", { headers: authHeaders() });
  document.querySelector("#storage-delete-list").innerHTML = data.length ? data.map((item) =>
    `<article class="data-card"><div><h3>${escapeHtml(item.name)}</h3><p>${classificationName(item.classification)} · ${item.is_archived ? "Архивировано" : "Не архивировано"}</p></div><button class="secondary-button confirmed-delete" data-id="${item.id}">Подтвердить безопасное удаление</button></article>`
  ).join("") : '<p class="panel-note">Наборов данных нет.</p>';
  document.querySelectorAll(".confirmed-delete").forEach((button) => button.addEventListener("click", async () => {
    const confirmed = await showActionDialog({
      title: "Подтвердить удаление?",
      message: "Набор данных и связанный файл будут удалены без возможности восстановления.",
      confirmText: "Удалить окончательно",
      destructive: true,
    });
    if (!confirmed) return;
    try { await request(`/api/v1/data/${button.dataset.id}/delete-confirm`, { method: "POST", headers: authHeaders() }); await renderStorage(); await loadDashboard(); showToast("Данные удалены."); } catch (error) { showToast(error.message, "error"); }
  }));
}

document.querySelector("#data-view-download").addEventListener("click", () => downloadData(
  document.querySelector("#data-view-download").dataset.id,
  document.querySelector("#data-view-download").dataset.fileName,
));
document.querySelector("#analyze-data-button").addEventListener("click", async () => {
  try { await renderRedundancy(); }
  catch (error) { showToast(`Не удалось проанализировать каталог: ${error.message}`, "error"); }
});
document.querySelector("#inventory-scan-button").addEventListener("click", async () => {
  try {
    const result = await request("/api/v1/data/inventory/scan", {
      method: "POST",
      headers: authHeaders(),
    });
    showToast(`Инвентаризация завершена: найдено ${result.source_files_seen}, добавлено ${result.added}, обновлено ${result.updated}, без изменений ${result.unchanged}.`);
    await loadDashboard();
  } catch (error) { showToast(error.message, "error"); }
});
document.querySelector("#storage-parameters-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await request("/api/v1/settings/storage", {
      method: "PATCH",
      headers: authHeaders(),
      body: JSON.stringify({
        cost_rub_per_gib_month: Number(document.querySelector("#storage-cost-rate").value),
        energy_kwh_per_tib_month: Number(document.querySelector("#storage-energy-rate").value),
        source: document.querySelector("#storage-source").value,
      }),
    });
    await renderStorage();
    if (["admin", "auditor"].includes(currentUser.role)) await renderAudit();
    showToast("Параметры расчёта сохранены.");
  } catch (error) { showToast(error.message, "error"); }
});
document.querySelector("#audit-export-button").addEventListener("click", async () => {
  try {
    const response = await fetch("/api/v1/audit/export", { headers: authHeaders() });
    if (!response.ok) throw new Error("Не удалось выгрузить журнал");
    const blob = await response.blob();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "audit-report.csv";
    link.click();
    URL.revokeObjectURL(link.href);
  } catch (error) { showToast(error.message, "error"); }
});
document.querySelector("#ecology-export-button").addEventListener("click", async () => {
  try {
    const response = await fetch("/api/v1/audit/ecology/export", { headers: authHeaders() });
    if (!response.ok) throw new Error("Не удалось выгрузить отчёт");
    const blob = await response.blob();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "storage-report.csv";
    link.click();
    URL.revokeObjectURL(link.href);
  } catch (error) { showToast(error.message, "error"); }
});
document.querySelector("#retention-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const dataId = document.querySelector("#retention-data-id").value;
  try {
    await request(`/api/v1/data/${dataId}/retention`, {
      method: "PATCH",
      headers: authHeaders(),
      body: JSON.stringify({
        classification: document.querySelector("#retention-classification").value,
        retention_days: Number(document.querySelector("#retention-days").value),
        archive_after_days: Number(document.querySelector("#archive-days").value),
      }),
    });
    document.querySelector("#retention-panel").hidden = true;
    await renderSteward();
  } catch (error) { showToast(error.message, "error"); }
});
document.querySelector("#full-backup-button").addEventListener("click", async () => {
  await createBackup("full");
});
document.querySelector("#incremental-backup-button").addEventListener("click", async () => {
  await createBackup("incremental");
});
document.querySelector("#lifecycle-button").addEventListener("click", async () => {
  try {
    const result = await request("/api/v1/lifecycle/process", { method: "POST", headers: authHeaders() });
    showToast(`Жизненный цикл выполнен: архивировано ${result.archived}, срок хранения истёк у ${result.retention_expired}.`);
    await renderStorage();
  } catch (error) { showToast(error.message, "error"); }
});
async function createBackup(backupType) {
  try {
    await request(`/api/v1/backups?backup_type=${backupType}`, { method: "POST", headers: authHeaders() });
    await renderStorage();
    showToast(backupType === "full" ? "Полная резервная копия создана." : "Инкрементальная резервная копия создана.");
  } catch (error) { showToast(error.message, "error"); }
}

authForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submitButton = authForm.querySelector("button[type=submit]");
  submitButton.disabled = true;
  message.hidden = true;
  try {
    const body = { email: authForm.email.value, password: authForm.password.value };
    if (isRegisterMode) {
      await request("/api/v1/auth/register", { method: "POST", body: JSON.stringify(body) });
      setMode(false); showMessage("Регистрация завершена. Теперь войдите в систему.", true);
      authForm.email.value = body.email; passwordInput.value = "";
    } else {
      const data = await request("/api/v1/auth/login", { method: "POST", body: JSON.stringify(body) });
      localStorage.setItem(tokenKey, data.access_token);
      showDashboard(await request("/api/v1/auth/me", { headers: authHeaders() }));
    }
  } catch (error) { showMessage(error.message); } finally { submitButton.disabled = false; }
});

document.querySelectorAll(".nav-button").forEach((button) => button.addEventListener("click", () => {
  document.querySelectorAll(".nav-button").forEach((item) => item.classList.toggle("active", item === button));
  document.querySelectorAll(".panel").forEach((panel) => { panel.hidden = panel.id !== button.dataset.panel; });
  if (button.dataset.panel === "stats-panel") {
    request("/api/v1/statistics", { headers: authHeaders() })
      .then(renderStatistics)
    .catch((error) => showToast(`Не удалось загрузить статистику: ${error.message}`, "error"));
  }
}));
document.querySelector("#refresh-button").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  button.classList.add("is-refreshing");
  try {
    await loadDashboard();
    showToast("Данные обновлены.");
  } catch (error) {
    showToast(`Не удалось обновить данные: ${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.classList.remove("is-refreshing");
  }
});
document.querySelector("#profile-button").addEventListener("click", () => { document.querySelector("#profile-email").value = currentUser.email; document.querySelector("#profile-panel").hidden = false; });
document.querySelector("#about-button").addEventListener("click", () => { document.querySelector("#about-panel").hidden = false; });
document.querySelectorAll(".modal-close").forEach((button) => button.addEventListener("click", () => { document.querySelector(`#${button.dataset.close}`).hidden = true; }));
document.querySelector("#profile-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const password = document.querySelector("#profile-password").value;
  try { showDashboard(await request("/api/v1/profile", { method: "PATCH", headers: authHeaders(), body: JSON.stringify({ email: document.querySelector("#profile-email").value, password: password || null }) })); document.querySelector("#profile-panel").hidden = true; showToast("Профиль обновлён."); } catch (error) { showToast(error.message, "error"); }
});
document.querySelector("#add-data-button").addEventListener("click", addData);
document.querySelector("#data-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!validateDataFile()) return;
  const formData = new FormData();
  formData.append("name", document.querySelector("#data-name").value);
  formData.append("data_type", document.querySelector("#data-type").value);
  formData.append("description", document.querySelector("#data-description").value);
  formData.append("content", document.querySelector("#data-content").value);
  const file = document.querySelector("#data-file").files[0];
  if (file) {
    formData.append("file", file);
    if (file.lastModified) formData.append("source_modified_at", new Date(file.lastModified).toISOString());
  }
  const dataId = document.querySelector("#data-id").value;
  try {
    await request(dataId ? `/api/v1/data/${dataId}` : "/api/v1/data", {
      method: dataId ? "PUT" : "POST", headers: authHeaders(), body: formData,
    });
    document.querySelector("#data-form-panel").hidden = true;
    await loadDashboard();
    showToast(dataId ? "Набор данных обновлён." : "Набор данных добавлен.");
  } catch (error) { showToast(error.message, "error"); }
});
document.querySelector("#request-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const requestedDurationMinutes = Number(document.querySelector("#request-duration").value);
  try {
    await request(`/api/v1/data/${document.querySelector("#request-data-id").value}/requests`, {
      method: "POST", headers: authHeaders(),
      body: JSON.stringify({
        reason: document.querySelector("#request-reason").value,
        requested_duration_minutes: requestedDurationMinutes,
      }),
    });
    document.querySelector("#request-panel").hidden = true;
    await loadDashboard();
    showToast("Заявка отправлена.");
  } catch (error) { showToast(error.message, "error"); }
});
function applyTableControls(target) {
  const search = (document.querySelector(`.table-search[data-target="${target}"]`)?.value || "").toLowerCase();
  const sort = document.querySelector(`.table-sort[data-target="${target}"]`)?.value || "";
  const list = document.querySelector(`#${target}`);
  const cards = [...list.children].filter((item) => item.matches(".data-card, .data-row"));
  const filters = [...document.querySelectorAll(`.table-filter[data-target="${target}"]`)];
  cards.forEach((item) => {
    const matchesSearch = item.textContent.toLowerCase().includes(search);
    const matchesFilters = filters.every((filter) => !filter.value || item.dataset[filter.dataset.field] === filter.value);
    item.hidden = !matchesSearch || !matchesFilters;
  });
  cards.sort((left, right) => {
    if (sort === "status") return left.textContent.localeCompare(right.textContent, "ru");
    if (sort === "name") {
      const leftName = left.querySelector("h3, td:first-child strong")?.textContent || "";
      const rightName = right.querySelector("h3, td:first-child strong")?.textContent || "";
      return leftName.localeCompare(rightName, "ru");
    }
    if (sort === "size") return Number(right.dataset.size || 0) - Number(left.dataset.size || 0);
    if (sort === "access") return (Date.parse(right.dataset.access || "") || 0) - (Date.parse(left.dataset.access || "") || 0);
    if (sort === "newest") return (Date.parse(right.dataset.created || "") || 0) - (Date.parse(left.dataset.created || "") || 0);
    return 0;
  });
  cards.forEach((card) => list.append(card));
}
document.querySelectorAll(".table-search, .table-filter").forEach((control) => control.addEventListener("input", () => applyTableControls(control.dataset.target)));
document.querySelectorAll(".table-filter, .table-sort").forEach((control) => control.addEventListener("change", () => applyTableControls(control.dataset.target)));
loginTab.addEventListener("click", () => setMode(false));
registerTab.addEventListener("click", () => setMode(true));
document.querySelector("#toggle-password").addEventListener("click", (event) => { const visible = passwordInput.type === "text"; passwordInput.type = visible ? "password" : "text"; event.currentTarget.textContent = visible ? "Показать" : "Скрыть"; });
document.querySelector("#logout-button").addEventListener("click", () => { localStorage.removeItem(tokenKey); dashboardView.hidden = true; authView.hidden = false; authForm.reset(); setMode(false); });

async function restoreSession() {
  const token = localStorage.getItem(tokenKey);
  if (!token) return;
  try {
    showDashboard(await request("/api/v1/auth/me", { headers: authHeaders() }));
  } catch (error) {
    if (error.status === 401 || error.status === 403) localStorage.removeItem(tokenKey);
    else showMessage(`Не удалось восстановить сессию: ${error.message}`);
  }
}

function clearSensitiveQueryParams() {
  const url = new URL(window.location.href);
  const sensitiveKeys = ["email", "password"];
  const hasSensitive = sensitiveKeys.some((key) => url.searchParams.has(key));
  if (!hasSensitive) return;

  sensitiveKeys.forEach((key) => url.searchParams.delete(key));
  const nextUrl = `${url.pathname}${url.search}${url.hash}`;
  window.history.replaceState({}, "", nextUrl);
}

clearSensitiveQueryParams();
restoreSession();
