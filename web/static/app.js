(function () {
  "use strict";

  var state = {
    step: 20000,
    stepBusy: false,
    loginBusy: false,
    loggedIn: false
  };

  function byId(id) {
    return document.getElementById(id);
  }

  var loginView = byId("login-view");
  var appView = byId("app-view");
  var loginForm = byId("login-form");
  var accountInput = byId("account");
  var passwordInput = byId("password");
  var loginBtn = byId("login-btn");
  var loginSpinner = byId("login-spinner");
  var loginError = byId("login-error");
  var maskedAccount = byId("masked-account");
  var logoutBtn = byId("logout-btn");
  var stepSlider = byId("step-slider");
  var stepNumber = byId("step-number");
  var stepDisplay = byId("step-display");
  var submitBtn = byId("submit-btn");
  var submitSpinner = byId("submit-spinner");
  var stepMessage = byId("step-message");
  var presetButtons = Array.prototype.slice.call(document.querySelectorAll(".preset-btn"));

  function showMessage(node, text, kind) {
    node.textContent = text;
    node.classList.remove("msg-error", "msg-success");
    node.classList.add(kind === "success" ? "msg-success" : "msg-error");
    node.hidden = false;
  }

  function hideMessage(node) {
    node.hidden = true;
    node.textContent = "";
    node.classList.remove("msg-error", "msg-success");
  }

  function errorDetail(result) {
    if (result && result.data && typeof result.data.detail === "string" && result.data.detail) {
      return result.data.detail;
    }
    if (result && result.status === 429) {
      return "操作过于频繁，请稍后重试";
    }
    return "操作失败，请稍后重试";
  }

  function requestJSON(path, options) {
    var opts = options || {};
    var init = {
      method: opts.method || "GET",
      credentials: "same-origin",
      headers: { "Accept": "application/json" }
    };
    if (Object.prototype.hasOwnProperty.call(opts, "body")) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    return fetch(path, init)
      .then(function (response) {
        return response
          .json()
          .catch(function () {
            return null;
          })
          .then(function (data) {
            return { status: response.status, data: data };
          });
      });
  }

  function showLogin(message) {
    state.loggedIn = false;
    appView.hidden = true;
    loginView.hidden = false;
    hideMessage(stepMessage);
    if (message) {
      showMessage(loginError, message, "error");
    } else {
      hideMessage(loginError);
    }
  }

  function showApp(masked) {
    state.loggedIn = true;
    maskedAccount.textContent = masked || "已登录";
    loginView.hidden = true;
    appView.hidden = false;
    hideMessage(loginError);
  }

  function setLoginLoading(loading) {
    state.loginBusy = loading;
    loginBtn.disabled = loading;
    loginBtn.setAttribute("aria-busy", loading ? "true" : "false");
    loginSpinner.hidden = !loading;
    var label = loginBtn.querySelector(".btn-label");
    if (label) {
      label.textContent = loading ? "登录中…" : "登录";
    }
  }

  function parseStep(raw) {
    var text = String(raw == null ? "" : raw).trim();
    if (!/^[0-9]{1,6}$/.test(text)) {
      return null;
    }
    var value = Number(text);
    if (!isFinite(value) || Math.floor(value) !== value || value < 1 || value > 98000) {
      return null;
    }
    return value;
  }

  function sliderValueFor(value) {
    var rounded = Math.round(value / 1000) * 1000;
    if (rounded < 1000) {
      return 1000;
    }
    if (rounded > 98000) {
      return 98000;
    }
    return rounded;
  }

  function syncPresets(value) {
    presetButtons.forEach(function (button) {
      var active = Number(button.getAttribute("data-step")) === value;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function refreshSubmitState() {
    var valid = parseStep(stepNumber.value) !== null;
    submitBtn.disabled = state.stepBusy || !valid;
  }

  function applyStep(value, options) {
    var opts = options || {};
    state.step = value;
    stepDisplay.textContent = String(value);
    if (opts.fromNumber) {
      stepSlider.value = String(sliderValueFor(value));
      stepNumber.removeAttribute("aria-invalid");
    } else if (opts.fromSlider) {
      stepNumber.value = String(value);
      stepNumber.removeAttribute("aria-invalid");
    } else {
      stepNumber.value = String(value);
      stepSlider.value = String(sliderValueFor(value));
      stepNumber.removeAttribute("aria-invalid");
    }
    syncPresets(value);
    refreshSubmitState();
  }

  function markInvalidStep() {
    stepNumber.setAttribute("aria-invalid", "true");
    stepDisplay.textContent = "—";
    presetButtons.forEach(function (button) {
      button.classList.remove("is-active");
      button.setAttribute("aria-pressed", "false");
    });
    refreshSubmitState();
  }

  function onNumberInput() {
    hideMessage(stepMessage);
    var raw = stepNumber.value;
    if (raw === "") {
      markInvalidStep();
      return;
    }
    var value = parseStep(raw);
    if (value === null) {
      markInvalidStep();
      return;
    }
    applyStep(value, { fromNumber: true });
  }

  function onSliderInput() {
    hideMessage(stepMessage);
    var value = parseStep(stepSlider.value);
    if (value === null) {
      return;
    }
    applyStep(value, { fromSlider: true });
  }

  function onPresetClick(event) {
    hideMessage(stepMessage);
    var value = parseStep(event.currentTarget.getAttribute("data-step"));
    if (value === null) {
      return;
    }
    applyStep(value, {});
  }

  function setStepLoading(loading) {
    state.stepBusy = loading;
    submitBtn.setAttribute("aria-busy", loading ? "true" : "false");
    submitSpinner.hidden = !loading;
    var label = submitBtn.querySelector(".btn-label");
    if (label) {
      label.textContent = loading ? "提交中…" : "修改步数";
    }
    logoutBtn.disabled = loading;
    stepSlider.disabled = loading;
    stepNumber.disabled = loading;
    presetButtons.forEach(function (button) {
      button.disabled = loading;
    });
    refreshSubmitState();
  }

  function handleLogin(event) {
    event.preventDefault();
    if (state.loginBusy) {
      return;
    }
    var account = accountInput.value.trim();
    var password = passwordInput.value;
    if (!account) {
      showMessage(loginError, "请输入手机号或邮箱", "error");
      accountInput.focus();
      return;
    }
    if (!password) {
      showMessage(loginError, "请输入密码", "error");
      passwordInput.focus();
      return;
    }
    hideMessage(loginError);
    setLoginLoading(true);
    requestJSON("/api/login", { method: "POST", body: { account: account, password: password } })
      .then(function (result) {
        if (result.status === 200 && result.data && result.data.authenticated) {
          passwordInput.value = "";
          showApp(result.data.account);
        } else {
          showMessage(loginError, errorDetail(result), "error");
        }
      })
      .catch(function () {
        showMessage(loginError, "无法连接服务，请稍后重试", "error");
      })
      .finally(function () {
        setLoginLoading(false);
      });
  }

  function handleSubmitStep() {
    if (state.stepBusy) {
      return;
    }
    var step = parseStep(stepNumber.value);
    if (step === null) {
      showMessage(stepMessage, "请输入 1–98000 之间的整数步数", "error");
      stepNumber.focus();
      return;
    }
    hideMessage(stepMessage);
    setStepLoading(true);
    requestJSON("/api/step", { method: "POST", body: { step: step } })
      .then(function (result) {
        if (result.status === 200 && result.data && result.data.ok) {
          showMessage(stepMessage, "已提交 " + step + " 步，修改成功", "success");
        } else if (result.status === 401) {
          showLogin(errorDetail(result));
        } else {
          showMessage(stepMessage, errorDetail(result), "error");
        }
      })
      .catch(function () {
        showMessage(stepMessage, "无法连接服务，请稍后重试", "error");
      })
      .finally(function () {
        setStepLoading(false);
      });
  }

  function handleLogout() {
    if (state.stepBusy || !state.loggedIn) {
      return;
    }
    logoutBtn.disabled = true;
    logoutBtn.textContent = "退出中…";
    requestJSON("/api/logout", { method: "POST" })
      .then(function (result) {
        if (result.status === 200) {
          passwordInput.value = "";
          accountInput.value = "";
          showLogin("");
          accountInput.focus();
        } else if (result.status === 401) {
          showLogin("");
        } else {
          showMessage(stepMessage, errorDetail(result), "error");
        }
      })
      .catch(function () {
        showMessage(stepMessage, "无法连接服务，请稍后重试", "error");
      })
      .finally(function () {
        logoutBtn.disabled = false;
        logoutBtn.textContent = "退出";
      });
  }

  function bindEvents() {
    loginForm.addEventListener("submit", handleLogin);
    logoutBtn.addEventListener("click", handleLogout);
    submitBtn.addEventListener("click", handleSubmitStep);
    stepSlider.addEventListener("input", onSliderInput);
    stepNumber.addEventListener("input", onNumberInput);
    stepNumber.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        handleSubmitStep();
      }
    });
    presetButtons.forEach(function (button) {
      button.addEventListener("click", onPresetClick);
    });
  }

  function init() {
    bindEvents();
    applyStep(20000, {});
    requestJSON("/api/me", { method: "GET" })
      .then(function (result) {
        if (result.status === 200 && result.data && result.data.authenticated) {
          showApp(result.data.account);
        } else {
          showLogin("");
        }
      })
      .catch(function () {
        showLogin("无法连接服务，请刷新页面重试");
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
