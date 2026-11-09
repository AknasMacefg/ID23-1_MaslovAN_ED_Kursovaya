const authView = document.querySelector("#auth-view");
const dashboardView = document.querySelector("#dashboard-view");
const authForm = document.querySelector("#auth-form");
const message = document.querySelector("#auth-message");
const loginTab = document.querySelector("#login-tab");
const registerTab = document.querySelector("#register-tab");
const passwordInput = document.querySelector("#password");
const tokenKey = "logidata_access_token";
let isRegisterMode = false;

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

function showDashboard(user) {
  authView.hidden = true;
  dashboardView.hidden = false;
  document.querySelector("#user-name").textContent = user.email.split("@")[0];
  document.querySelector("#account-role").textContent = user.role === "admin" ? "Администратор" : "Пользователь";
}

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || "Не удалось выполнить запрос");
  return data;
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
      setMode(false);
      showMessage("Регистрация завершена. Теперь войдите в систему.", true);
      authForm.email.value = body.email;
      passwordInput.value = "";
    } else {
      const data = await request("/api/v1/auth/login", { method: "POST", body: JSON.stringify(body) });
      localStorage.setItem(tokenKey, data.access_token);
      const user = await request("/api/v1/auth/me", { headers: { Authorization: `Bearer ${data.access_token}` } });
      showDashboard(user);
    }
  } catch (error) {
    showMessage(error.message);
  } finally {
    submitButton.disabled = false;
  }
});

async function restoreSession() {
  const token = localStorage.getItem(tokenKey);
  if (!token) return;
  try {
    const user = await request("/api/v1/auth/me", { headers: { Authorization: `Bearer ${token}` } });
    showDashboard(user);
  } catch {
    localStorage.removeItem(tokenKey);
  }
}

loginTab.addEventListener("click", () => setMode(false));
registerTab.addEventListener("click", () => setMode(true));
document.querySelector("#toggle-password").addEventListener("click", (event) => {
  const visible = passwordInput.type === "text";
  passwordInput.type = visible ? "password" : "text";
  event.currentTarget.textContent = visible ? "Показать" : "Скрыть";
});
document.querySelector("#logout-button").addEventListener("click", () => {
  localStorage.removeItem(tokenKey);
  dashboardView.hidden = true;
  authView.hidden = false;
  authForm.reset();
  setMode(false);
});
restoreSession();
