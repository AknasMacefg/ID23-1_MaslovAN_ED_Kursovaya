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
  if (!response.ok) throw new Error(data.detail || "Не удалось выполнить запрос");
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

function showDashboard(user) {
  currentUser = user;
  authView.hidden = true;
  dashboardView.hidden = false;
  document.querySelector("#user-name").textContent = user.email.split("@")[0];
  document.querySelector("#account-role").textContent = roleName(user.role);
  const privileged = user.role === "admin" || user.role === "data_owner";
  document.querySelectorAll(".privileged").forEach((element) => {
    element.hidden = element.dataset.panel === "users-panel" ? user.role !== "admin" : !privileged;
  });
  document.querySelector("#users-panel").hidden = user.role !== "admin";
  document.querySelector('[data-panel="audit-panel"]').hidden = !["admin", "auditor"].includes(user.role);
  document.querySelector('[data-panel="steward-panel"]').hidden = !["admin", "data_steward"].includes(user.role);
  document.querySelector('[data-panel="storage-panel"]').hidden = !["admin", "storage_admin"].includes(user.role);
  if (user.role === "admin") document.querySelector('[data-panel="users-panel"]').hidden = false;
  loadDashboard();
}

async function loadDashboard() {
  const [data, requests] = await Promise.all([
    request("/api/v1/data", { headers: authHeaders() }),
    request("/api/v1/data/requests/mine", { headers: authHeaders() }),
  ]);
  document.querySelector("#data-count").textContent = data.filter((item) => item.has_access).length;
  document.querySelector("#request-count").textContent = requests.length;
  dataRows = data;
  myRequestRows = requests;
  renderData(dataRows);
  renderRequests(myRequestRows);
  if (currentUser.role === "admin" || currentUser.role === "data_owner") await renderOwnerRequests();
  if (currentUser.role === "admin") await renderUsers();
  if (["admin", "auditor"].includes(currentUser.role)) await renderAudit();
  if (["admin", "data_steward"].includes(currentUser.role)) await renderSteward();
  if (["admin", "storage_admin"].includes(currentUser.role)) await renderStorage();
}

function renderData(data) {
  const list = document.querySelector("#data-list");
  list.innerHTML = data.length ? data.map((item) => `
    <article class="data-card" data-type="${item.data_type}">
      <div><h3>${escapeHtml(item.name)}</h3><p><span class="data-type">${escapeHtml(item.data_type)}</span> · ${item.has_access ? escapeHtml(item.description || "Описание отсутствует") : "Подайте заявку, чтобы получить доступ к содержимому."}</p></div>
      <div class="card-actions">${item.has_access
        ? `<button class="secondary-button view-data" data-id="${item.id}">Открыть</button><button class="secondary-button download-data" data-id="${item.id}" data-file-name="${escapeHtml(item.file_name || "")}">Скачать</button>`
        : `<button class="secondary-button request-access" data-id="${item.id}">Запросить доступ</button>`}${(currentUser.role === "admin" || item.owner_id === currentUser.id) ? `<button class="secondary-button edit-data" data-id="${item.id}">Изменить</button><button class="secondary-button delete-data" data-id="${item.id}">Удалить</button>` : ""}</div>
    </article>`).join("") : '<p class="panel-note">Данных пока нет.</p>';
  list.querySelectorAll(".request-access").forEach((button) => button.addEventListener("click", () => openRequestForm(button.dataset.id)));
  list.querySelectorAll(".view-data").forEach((button) => button.addEventListener("click", () => viewData(button.dataset.id)));
  list.querySelectorAll(".download-data").forEach((button) => button.addEventListener("click", () => downloadData(button.dataset.id, button.dataset.fileName)));
  list.querySelectorAll(".edit-data").forEach((button) => button.addEventListener("click", () => editData(button.dataset.id, data)));
  list.querySelectorAll(".delete-data").forEach((button) => button.addEventListener("click", async () => {
    if (confirm("Удалить этот набор данных?")) { await request(`/api/v1/data/${button.dataset.id}`, { method: "DELETE", headers: authHeaders() }); loadDashboard(); }
  }));
}

async function addData() {
  document.querySelector("#data-form").reset();
  document.querySelector("#data-id").value = "";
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
  document.querySelector("#data-form-title").textContent = "Изменить данные";
  document.querySelector("#data-form-panel").hidden = false;
}

function renderRequests(requests) {
  document.querySelector("#my-requests").innerHTML = requests.length ? requests.map((item) =>
    `<article class="data-card" data-status="${item.status}"><div><h3>${escapeHtml(item.data_name || `Данные #${item.data_id}`)}</h3><p><span class="data-type">${escapeHtml(item.data_type || "other")}</span> · ${escapeHtml(item.reason)}</p></div><span class="request-status ${item.status}">${item.status === "approved" ? "Одобрена" : item.status === "rejected" ? "Отклонена" : "На рассмотрении"}</span></article>`
  ).join("") : '<p class="panel-note">Вы ещё не отправляли заявки.</p>';
}

function openRequestForm(dataId) {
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
      if (fileResponse.ok) {
        document.querySelector("#data-view-content").textContent = await fileResponse.text();
      }
    }
  } catch (error) { alert(error.message); }
}

async function downloadData(dataId, fileName = "") {
  const response = await fetch(`/api/v1/data/${dataId}/download`, { headers: authHeaders() });
  if (!response.ok) { alert("Не удалось скачать данные"); return; }
  const blob = await response.blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  const disposition = response.headers.get("Content-Disposition") || "";
  const serverName = disposition.match(/filename="([^"]+)"/)?.[1];
  link.download = serverName || fileName || `data-${dataId}.txt`;
  link.click();
  URL.revokeObjectURL(link.href);
}

async function renderOwnerRequests() {
  ownerRequestRows = await request("/api/v1/data/requests/owner", { headers: authHeaders() });
  document.querySelector("#owner-requests").innerHTML = ownerRequestRows.length ? ownerRequestRows.map((item) =>
    `<article class="data-card" data-status="${item.status}"><div><h3>${escapeHtml(item.data_name)} — ${escapeHtml(item.user_email)}</h3><p><span class="data-type">${escapeHtml(item.data_type || "other")}</span> · ${escapeHtml(item.reason)}<br>до ${new Date(item.access_until).toLocaleString("ru-RU")}</p></div><div class="card-actions">${item.status === "pending" ? `<button class="secondary-button approve-request" data-id="${item.id}">Принять</button><button class="secondary-button reject-request" data-id="${item.id}">Отклонить</button>` : `<span class="request-status ${item.status}">${item.status}</span>`}</div></article>`
  ).join("") : '<p class="panel-note">Новых заявок нет.</p>';
  document.querySelectorAll(".approve-request").forEach((button) => button.addEventListener("click", async () => { await request(`/api/v1/data/requests/${button.dataset.id}/approve`, { method: "POST", headers: authHeaders() }); loadDashboard(); }));
  document.querySelectorAll(".reject-request").forEach((button) => button.addEventListener("click", async () => { const reason = prompt("Причина отказа:"); if (reason) { await request(`/api/v1/data/requests/${button.dataset.id}/reject?rejection_reason=${encodeURIComponent(reason)}`, { method: "POST", headers: authHeaders() }); loadDashboard(); } }));
}

async function renderUsers() {
  userRows = await request("/api/v1/users", { headers: authHeaders() });
  document.querySelector("#users-list").innerHTML = userRows.map((user) =>
    `<article class="data-card" data-status="${user.is_active ? "active" : "blocked"}" data-role="${user.role}"><div><h3>${escapeHtml(user.email)}</h3><p>${user.is_active ? "Активен" : "Заблокирован"} · ${roleName(user.role)}</p></div><div class="card-actions"><select class="role-select" data-id="${user.id}"><option value="user" ${user.role === "user" ? "selected" : ""}>Пользователь</option><option value="data_owner" ${user.role === "data_owner" ? "selected" : ""}>Владелец данных</option><option value="auditor" ${user.role === "auditor" ? "selected" : ""}>Аудитор</option><option value="data_steward" ${user.role === "data_steward" ? "selected" : ""}>Специалист по управлению данными</option><option value="storage_admin" ${user.role === "storage_admin" ? "selected" : ""}>Администратор хранилища</option><option value="admin" ${user.role === "admin" ? "selected" : ""}>Администратор</option></select><button class="secondary-button status-button" data-id="${user.id}" data-active="${user.is_active}">${user.is_active ? "Заблокировать" : "Разблокировать"}</button></div></article>`
  ).join("");
  document.querySelectorAll(".role-select").forEach((select) => select.addEventListener("change", async () => {
    await request(`/api/v1/users/${select.dataset.id}/role`, { method: "PATCH", headers: authHeaders(), body: JSON.stringify({ role: select.value }) });
  }));
  document.querySelectorAll(".status-button").forEach((button) => button.addEventListener("click", async () => {
    try {
      await request(`/api/v1/users/${button.dataset.id}/status?is_active=${button.dataset.active !== "true"}`, { method: "PATCH", headers: authHeaders() });
      await renderUsers();
    } catch (error) { alert(error.message); }
  }));
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" })[char]);
}

async function renderAudit() {
  const events = await request("/api/v1/audit", { headers: authHeaders() });
  document.querySelector("#audit-list").innerHTML = events.length ? events.map((event) =>
    `<article class="data-card" data-action="${event.action}"><div><h3>${escapeHtml(event.action)}</h3><p>${escapeHtml(event.actor_email)} · ${escapeHtml(event.data_name || "Системное действие")}<br>${escapeHtml(event.details)}</p></div><time>${new Date(event.created_at).toLocaleString("ru-RU")}</time></article>`
  ).join("") : '<p class="panel-note">Событий пока нет.</p>';
  const ecology = await request("/api/v1/audit/ecology", { headers: authHeaders() });
  document.querySelector("#ecology-storage").textContent = `${(ecology.upload_bytes / 1024 / 1024).toFixed(2)} МБ`;
  document.querySelector("#ecology-details").textContent = `Резервные копии: ${(ecology.backup_bytes / 1024 / 1024).toFixed(2)} МБ · Расчётная стоимость: ${ecology.estimated_monthly_cost_rub} руб./мес · Энергия: ${ecology.estimated_monthly_energy_kwh} кВт·ч`;
}

async function renderSteward() {
  const data = await request("/api/v1/data", { headers: authHeaders() });
  document.querySelector("#steward-list").innerHTML = data.length ? data.map((item) =>
    `<article class="data-card" data-classification="${item.classification || "internal"}"><div><h3>${escapeHtml(item.name)}</h3><p>${escapeHtml(item.classification || "internal")} · Хранение: ${item.retention_days || "не задано"} дн. · Архив: ${item.archive_after_days || "не задано"} дн.</p></div><div class="card-actions"><button class="secondary-button retention-button" data-id="${item.id}">Правила хранения</button><button class="secondary-button quality-button" data-id="${item.id}">Проверка качества</button><button class="secondary-button archive-button" data-id="${item.id}">В архив</button></div></article>`
  ).join("") : '<p class="panel-note">Наборов данных нет.</p>';
  document.querySelectorAll(".retention-button").forEach((button) => button.addEventListener("click", () => openRetention(button.dataset.id, data)));
  document.querySelectorAll(".quality-button").forEach((button) => button.addEventListener("click", async () => {
    const result = prompt("Результат проверки качества:");
    if (!result) return;
    const duplicate = confirm("Подтвердить выявленный дубль?");
    await request(`/api/v1/data/${button.dataset.id}/quality-check`, { method: "POST", headers: authHeaders(), body: JSON.stringify({ duplicate_confirmed: duplicate, result }) });
    await renderSteward();
  }));
  document.querySelectorAll(".archive-button").forEach((button) => button.addEventListener("click", async () => {
    await request(`/api/v1/data/${button.dataset.id}/archive`, { method: "POST", headers: authHeaders() });
    await renderSteward();
  }));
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
    `<article class="data-card"><div><h3>${escapeHtml(backup.file_name)}</h3><p>${backup.backup_type} · ${backup.status} · ${(backup.size_bytes / 1024).toFixed(1)} КБ<br><small>${escapeHtml(backup.checksum)}</small></p></div><div class="card-actions"><button class="secondary-button verify-backup" data-id="${backup.id}">Проверить целостность</button><button class="secondary-button restore-backup" data-id="${backup.id}">Восстановить</button></div></article>`
  ).join("") : '<p class="panel-note">Резервных копий пока нет.</p>';
  document.querySelectorAll(".verify-backup").forEach((button) => button.addEventListener("click", async () => {
    try { await request(`/api/v1/backups/${button.dataset.id}/verify`, { method: "POST", headers: authHeaders() }); await renderStorage(); } catch (error) { alert(error.message); }
  }));
  document.querySelectorAll(".restore-backup").forEach((button) => button.addEventListener("click", async () => {
    if (!confirm("Восстановить данные из выбранной копии?")) return;
    try { await request(`/api/v1/backups/${button.dataset.id}/restore`, { method: "POST", headers: authHeaders() }); await renderStorage(); } catch (error) { alert(error.message); }
  }));
  const ecology = await request("/api/v1/audit/ecology", { headers: authHeaders() });
  document.querySelector("#storage-summary").innerHTML = `<article class="stat-card"><span class="stat-label">Файлы</span><strong>${(ecology.upload_bytes / 1024 / 1024).toFixed(2)} МБ</strong></article><article class="stat-card"><span class="stat-label">Копии</span><strong>${(ecology.backup_bytes / 1024 / 1024).toFixed(2)} МБ</strong></article><article class="stat-card"><span class="stat-label">Расчёт стоимости</span><strong>${ecology.estimated_monthly_cost_rub} ₽</strong></article>`;
  const data = await request("/api/v1/data", { headers: authHeaders() });
  document.querySelector("#storage-delete-list").innerHTML = data.length ? data.map((item) =>
    `<article class="data-card"><div><h3>${escapeHtml(item.name)}</h3><p>${escapeHtml(item.classification || "internal")} · ${item.is_archived ? "Архивировано" : "Не архивировано"}</p></div><button class="secondary-button confirmed-delete" data-id="${item.id}">Подтвердить безопасное удаление</button></article>`
  ).join("") : '<p class="panel-note">Наборов данных нет.</p>';
  document.querySelectorAll(".confirmed-delete").forEach((button) => button.addEventListener("click", async () => {
    if (!confirm("Подтвердить безопасное удаление без возможности восстановления?")) return;
    try { await request(`/api/v1/data/${button.dataset.id}/delete-confirm`, { method: "POST", headers: authHeaders() }); await renderStorage(); await loadDashboard(); } catch (error) { alert(error.message); }
  }));
}

document.querySelector("#data-view-download").addEventListener("click", () => downloadData(
  document.querySelector("#data-view-download").dataset.id,
  document.querySelector("#data-view-download").dataset.fileName,
));
document.querySelector("#audit-export-button").addEventListener("click", async () => {
  const response = await fetch("/api/v1/audit/export", { headers: authHeaders() });
  if (!response.ok) { alert("Не удалось выгрузить журнал"); return; }
  const blob = await response.blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "audit-report.csv";
  link.click();
  URL.revokeObjectURL(link.href);
});
document.querySelector("#ecology-export-button").addEventListener("click", async () => {
  const response = await fetch("/api/v1/audit/ecology/export", { headers: authHeaders() });
  if (!response.ok) { alert("Не удалось выгрузить отчёт"); return; }
  const blob = await response.blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "ecology-report.csv";
  link.click();
  URL.revokeObjectURL(link.href);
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
  } catch (error) { alert(error.message); }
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
    alert(`Жизненный цикл выполнен: архивировано ${result.archived}, срок хранения истёк у ${result.retention_expired}`);
    await renderStorage();
  } catch (error) { alert(error.message); }
});
async function createBackup(backupType) {
  try {
    await request(`/api/v1/backups?backup_type=${backupType}`, { method: "POST", headers: authHeaders() });
    await renderStorage();
  } catch (error) { alert(error.message); }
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
}));
document.querySelector("#profile-button").addEventListener("click", () => { document.querySelector("#profile-email").value = currentUser.email; document.querySelector("#profile-panel").hidden = false; });
document.querySelector("#about-button").addEventListener("click", () => { document.querySelector("#about-panel").hidden = false; });
document.querySelectorAll(".modal-close").forEach((button) => button.addEventListener("click", () => { document.querySelector(`#${button.dataset.close}`).hidden = true; }));
document.querySelector("#profile-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const password = document.querySelector("#profile-password").value;
  try { showDashboard(await request("/api/v1/profile", { method: "PATCH", headers: authHeaders(), body: JSON.stringify({ email: document.querySelector("#profile-email").value, password: password || null }) })); document.querySelector("#profile-panel").hidden = true; } catch (error) { alert(error.message); }
});
document.querySelector("#add-data-button").addEventListener("click", addData);
document.querySelector("#data-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const formData = new FormData();
  formData.append("name", document.querySelector("#data-name").value);
  formData.append("data_type", document.querySelector("#data-type").value);
  formData.append("description", document.querySelector("#data-description").value);
  formData.append("content", document.querySelector("#data-content").value);
  const file = document.querySelector("#data-file").files[0];
  if (file) formData.append("file", file);
  const dataId = document.querySelector("#data-id").value;
  try {
    await request(dataId ? `/api/v1/data/${dataId}` : "/api/v1/data", {
      method: dataId ? "PUT" : "POST", headers: authHeaders(), body: formData,
    });
    document.querySelector("#data-form-panel").hidden = true;
    await loadDashboard();
  } catch (error) { alert(error.message); }
});
document.querySelector("#request-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const minutes = Number(document.querySelector("#request-duration").value);
  const accessUntil = new Date(Date.now() + minutes * 60 * 1000).toISOString();
  try {
    await request(`/api/v1/data/${document.querySelector("#request-data-id").value}/requests`, {
      method: "POST", headers: authHeaders(),
      body: JSON.stringify({ reason: document.querySelector("#request-reason").value, access_until: accessUntil }),
    });
    document.querySelector("#request-panel").hidden = true;
    await loadDashboard();
  } catch (error) { alert(error.message); }
});
function applyTableControls(target) {
  const search = document.querySelector(`.table-search[data-target="${target}"]`).value.toLowerCase();
  const sort = document.querySelector(`.table-sort[data-target="${target}"]`).value;
  const list = document.querySelector(`#${target}`);
  const cards = [...list.children].filter((item) => item.matches(".data-card"));
  const filters = [...document.querySelectorAll(`.table-filter[data-target="${target}"]`)];
  cards.forEach((item) => {
    const matchesSearch = item.textContent.toLowerCase().includes(search);
    const matchesFilters = filters.every((filter) => !filter.value || item.dataset[filter.dataset.field] === filter.value);
    item.hidden = !matchesSearch || !matchesFilters;
  });
  cards.sort((left, right) => sort === "status"
    ? left.textContent.localeCompare(right.textContent, "ru")
    : sort === "name" ? left.querySelector("h3").textContent.localeCompare(right.querySelector("h3").textContent, "ru") : 0);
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
  try { showDashboard(await request("/api/v1/auth/me", { headers: authHeaders() })); } catch { localStorage.removeItem(tokenKey); }
}
restoreSession();
