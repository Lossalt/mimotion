/// <reference path="../types/tapp-sdk.d.ts" />
(function () {
  'use strict';

  var core = require('../core.js');

  var SESSION_KEY = 'mimotion.session';
  var TRANSPORT_ERROR = '无法连接服务，请稍后重试';
  var UNAUTHORIZED_ERROR = 'Tapp API 凭据未配置或无效，请在 Myriad 的 Tapp 详情页配置后重试';
  var INVALID_SESSION_ERROR = '登录已失效，请重新登录';
  var DEFAULT_ERROR = '操作失败，请稍后重试';
  var INVALID_RESPONSE_ERROR = '服务返回异常，请稍后重试';

  function getTapp() {
    try {
      if (typeof Tapp !== 'undefined' && Tapp) {
        return Tapp;
      }
    } catch (error) {
      // 宿主未注入时按不可用处理。
    }
    return null;
  }

  function normalizeResponse(value) {
    var data = value;
    if (typeof data === 'string') {
      try {
        data = JSON.parse(data);
      } catch (error) {
        return { ok: false, code: 'invalid_response', message: INVALID_RESPONSE_ERROR };
      }
    }
    if (!data || typeof data !== 'object' || Array.isArray(data) || typeof data.ok !== 'boolean') {
      return { ok: false, code: 'invalid_response', message: INVALID_RESPONSE_ERROR };
    }
    return data;
  }

  function rpc(request) {
    var tapp = getTapp();
    if (!tapp || typeof tapp.api !== 'function') {
      return Promise.reject(new Error('Tapp.api unavailable'));
    }
    return Promise.resolve()
      .then(function () {
        // 只能经 Tapp.api 出站；API key 与 Myriad 用户头由宿主注入。
        return tapp.api('rpc', { payload: JSON.stringify(request) });
      })
      .then(normalizeResponse);
  }

  function storageGet(key) {
    var tapp = getTapp();
    if (!tapp || !tapp.storage || typeof tapp.storage.get !== 'function') {
      return Promise.resolve(null);
    }
    try {
      return Promise.resolve(tapp.storage.get(key)).catch(function () {
        return null;
      });
    } catch (error) {
      return Promise.resolve(null);
    }
  }

  function storageSet(key, value) {
    var tapp = getTapp();
    if (!tapp || !tapp.storage || typeof tapp.storage.set !== 'function') {
      return Promise.resolve(false);
    }
    try {
      return Promise.resolve(tapp.storage.set(key, value)).then(
        function () {
          return true;
        },
        function () {
          return false;
        }
      );
    } catch (error) {
      return Promise.resolve(false);
    }
  }

  function storageRemove(key) {
    var tapp = getTapp();
    if (!tapp || !tapp.storage || typeof tapp.storage.remove !== 'function') {
      return Promise.resolve(false);
    }
    try {
      return Promise.resolve(tapp.storage.remove(key)).then(
        function () {
          return true;
        },
        function () {
          return false;
        }
      );
    } catch (error) {
      return Promise.resolve(false);
    }
  }

  function parseStoredSession(value) {
    var data = value;
    if (typeof data === 'string') {
      try {
        data = JSON.parse(data);
      } catch (error) {
        return null;
      }
    }
    if (!data || typeof data !== 'object') {
      return null;
    }
    var token = typeof data.token === 'string' ? data.token.trim() : '';
    if (!token) {
      return null;
    }
    var account = typeof data.account === 'string' ? data.account.trim() : '';
    return { token: token, account: account };
  }

  function errorText(response) {
    var data = response && typeof response === 'object' ? response : {};
    if (data.code === 'unauthorized') {
      return UNAUTHORIZED_ERROR;
    }
    if (typeof data.message === 'string' && data.message.trim()) {
      return data.message.trim();
    }
    return DEFAULT_ERROR;
  }

  function sessionToken(session) {
    return session && typeof session.token === 'string' ? session.token : '';
  }

  function boot() {
    var tapp = getTapp();
    if (tapp && tapp.lifecycle && typeof tapp.lifecycle.onReady === 'function') {
      tapp.lifecycle.onReady(function () {
        init();
      });
      return;
    }
    // 本地预览或宿主未注入时：等 DOM 就绪后再初始化。
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', init);
    } else {
      init();
    }
  }

  function init() {
    var root = document.getElementById('tapp-content') || document.getElementById('tapp-root') || document;
    var state = {
      loggedIn: false,
      loginBusy: false,
      stepBusy: false,
      maskedAccount: '',
      session: null,
      epoch: 0,
      destroyed: false,
    };

    var els = {
      loginView: root.querySelector('[data-el="login-view"]'),
      appView: root.querySelector('[data-el="app-view"]'),
      account: root.querySelector('[data-el="account"]'),
      password: root.querySelector('[data-el="password"]'),
      loginBtn: root.querySelector('[data-el="login-btn"]'),
      loginSpinner: root.querySelector('[data-el="login-spinner"]'),
      loginError: root.querySelector('[data-el="login-error"]'),
      maskedAccount: root.querySelector('[data-el="masked-account"]'),
      logoutBtn: root.querySelector('[data-el="logout-btn"]'),
      appMessage: root.querySelector('[data-el="app-message"]'),
      stepSlider: root.querySelector('[data-el="step-slider"]'),
      stepNumber: root.querySelector('[data-el="step-number"]'),
      stepDisplay: root.querySelector('[data-el="step-display"]'),
      submitBtn: root.querySelector('[data-el="submit-btn"]'),
      submitSpinner: root.querySelector('[data-el="submit-spinner"]'),
      stepMessage: root.querySelector('[data-el="step-message"]'),
    };
    var presetButtons = Array.prototype.slice.call(root.querySelectorAll('.preset-btn'));

    function showMessage(node, text, kind) {
      if (!node) return;
      node.textContent = text;
      node.classList.remove('msg-error', 'msg-success');
      node.classList.add(kind === 'success' ? 'msg-success' : 'msg-error');
      node.hidden = false;
    }

    function hideMessage(node) {
      if (!node) return;
      node.hidden = true;
      node.textContent = '';
      node.classList.remove('msg-error', 'msg-success');
    }

    function showLogin(message) {
      state.loggedIn = false;
      if (els.appView) els.appView.hidden = true;
      if (els.loginView) els.loginView.hidden = false;
      hideMessage(els.appMessage);
      hideMessage(els.stepMessage);
      if (message) {
        showMessage(els.loginError, message, 'error');
      } else {
        hideMessage(els.loginError);
      }
    }

    function showApp(masked, message) {
      state.loggedIn = true;
      state.maskedAccount = masked || core.maskAccount('');
      if (els.maskedAccount) els.maskedAccount.textContent = state.maskedAccount;
      if (els.loginView) els.loginView.hidden = true;
      if (els.appView) els.appView.hidden = false;
      hideMessage(els.loginError);
      hideMessage(els.stepMessage);
      if (message) {
        showMessage(els.appMessage, message, 'success');
      } else {
        hideMessage(els.appMessage);
      }
    }

    function setLoginLoading(loading, busyLabel) {
      state.loginBusy = loading;
      if (els.loginBtn) {
        els.loginBtn.disabled = loading;
        els.loginBtn.setAttribute('aria-busy', loading ? 'true' : 'false');
        var label = els.loginBtn.querySelector('.btn-label');
        if (label) label.textContent = loading ? (busyLabel || '登录中…') : '登录';
      }
      if (els.loginSpinner) els.loginSpinner.hidden = !loading;
      if (els.account) els.account.disabled = loading;
      if (els.password) els.password.disabled = loading;
    }

    function refreshSubmitState() {
      var valid = core.parseStep(els.stepNumber.value) !== null;
      if (els.submitBtn) els.submitBtn.disabled = state.stepBusy || !valid;
    }

    function syncPresets(value) {
      presetButtons.forEach(function (button) {
        var active = Number(button.getAttribute('data-step')) === value;
        button.classList.toggle('is-active', active);
        button.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
    }

    function applyStep(value, options) {
      var opts = options || {};
      if (els.stepDisplay) els.stepDisplay.textContent = String(value);
      if (els.stepNumber) {
        if (opts.fromNumber) {
          els.stepNumber.removeAttribute('aria-invalid');
        } else {
          els.stepNumber.value = String(value);
          els.stepNumber.removeAttribute('aria-invalid');
        }
      }
      if (els.stepSlider) {
        if (opts.fromSlider) {
          // 滑块已经是用户拖到的值，不需要回写。
        } else {
          els.stepSlider.value = String(core.sliderValueFor(value));
        }
      }
      syncPresets(value);
      refreshSubmitState();
    }

    function markInvalidStep() {
      if (els.stepNumber) els.stepNumber.setAttribute('aria-invalid', 'true');
      if (els.stepDisplay) els.stepDisplay.textContent = '—';
      presetButtons.forEach(function (button) {
        button.classList.remove('is-active');
        button.setAttribute('aria-pressed', 'false');
      });
      refreshSubmitState();
    }

    function onNumberInput() {
      hideMessage(els.stepMessage);
      var raw = els.stepNumber.value;
      if (raw === '') {
        markInvalidStep();
        return;
      }
      var value = core.parseStep(raw);
      if (value === null) {
        markInvalidStep();
        return;
      }
      applyStep(value, { fromNumber: true });
    }

    function onSliderInput() {
      hideMessage(els.stepMessage);
      var value = core.parseStep(els.stepSlider.value);
      if (value === null) return;
      applyStep(value, { fromSlider: true });
    }

    function onPresetClick(event) {
      hideMessage(els.stepMessage);
      var value = core.parseStep(event.currentTarget.getAttribute('data-step'));
      if (value === null) return;
      applyStep(value, {});
    }

    function setStepLoading(loading) {
      state.stepBusy = loading;
      if (els.submitBtn) {
        els.submitBtn.setAttribute('aria-busy', loading ? 'true' : 'false');
        var label = els.submitBtn.querySelector('.btn-label');
        if (label) label.textContent = loading ? '提交中…' : '修改步数';
      }
      if (els.submitSpinner) els.submitSpinner.hidden = !loading;
      if (els.logoutBtn) els.logoutBtn.disabled = loading;
      if (els.stepSlider) els.stepSlider.disabled = loading;
      if (els.stepNumber) els.stepNumber.disabled = loading;
      presetButtons.forEach(function (button) {
        button.disabled = loading;
      });
      refreshSubmitState();
    }

    function persistSession(session) {
      // 存储被拒或不可用时保持内存里的 state.session，本次页面内仍可登录/改步；
      // 持久化失败不阻挡主流程。
      storageSet(SESSION_KEY, { token: session.token, account: session.account });
    }

    function forgetSession() {
      state.session = null;
      // 删除失败不影响本地退出。
      storageRemove(SESSION_KEY);
    }

    function clearSessionAndShowLogin(message) {
      forgetSession();
      state.maskedAccount = '';
      if (els.maskedAccount) els.maskedAccount.textContent = '';
      if (els.password) els.password.value = '';
      showLogin(message || INVALID_SESSION_ERROR);
    }

    function restoreSession() {
      var epoch = state.epoch;
      storageGet(SESSION_KEY).then(function (raw) {
        if (state.destroyed || epoch !== state.epoch) return null;
        var stored = parseStoredSession(raw);
        if (!stored) {
          if (raw !== null && raw !== undefined) {
            // 损坏的数据顺手清掉，避免下次继续触发。
            storageRemove(SESSION_KEY);
          }
          showLogin('');
          return null;
        }

        state.session = { token: stored.token, account: stored.account };
        setLoginLoading(true, '正在恢复登录…');
        return rpc({ action: 'me', session: stored.token })
          .then(
            function (response) {
              if (state.destroyed || epoch !== state.epoch) return;
              if (response.ok === true) {
                var account = typeof response.account === 'string' && response.account
                  ? response.account
                  : stored.account;
                var masked = core.maskAccount(account);
                state.session = { token: stored.token, account: masked };
                showApp(masked, '已恢复登录状态。');
              } else if (response.code === 'invalid_session') {
                clearSessionAndShowLogin(response.message || INVALID_SESSION_ERROR);
              } else {
                clearSessionAndShowLogin(errorText(response));
              }
            },
            function () {
              if (state.destroyed || epoch !== state.epoch) return;
              clearSessionAndShowLogin(TRANSPORT_ERROR);
            }
          )
          .then(function () {
            if (state.destroyed || epoch !== state.epoch) return;
            setLoginLoading(false);
          });
      }).catch(function () {
        // 存储读取本身失败时按“没有保存的会话”处理，保持登录界面可用。
        if (state.destroyed || epoch !== state.epoch) return;
        showLogin('');
      });
    }

    function handleLogin(event) {
      if (event && typeof event.preventDefault === 'function') event.preventDefault();
      if (state.loginBusy) return;

      var account = els.account ? els.account.value.trim() : '';
      var password = els.password ? els.password.value : '';
      if (!account) {
        showMessage(els.loginError, '请输入手机号或邮箱', 'error');
        if (els.account) els.account.focus();
        return;
      }
      if (!password) {
        showMessage(els.loginError, '请输入密码', 'error');
        if (els.password) els.password.focus();
        return;
      }

      hideMessage(els.loginError);
      state.epoch += 1;
      var epoch = state.epoch;
      setLoginLoading(true);

      rpc({ action: 'login', account: account, password: password })
        .then(
          function (response) {
            if (state.destroyed || epoch !== state.epoch) return;
            if (response.ok === true) {
              var token = typeof response.session === 'string' ? response.session.trim() : '';
              if (!token) {
                showMessage(els.loginError, INVALID_RESPONSE_ERROR, 'error');
                return;
              }
              var accountLabel = typeof response.account === 'string' && response.account
                ? response.account
                : account;
              var masked = core.maskAccount(accountLabel);
              state.session = { token: token, account: masked };
              persistSession(state.session);
              // 只保存会话 token 与脱敏账号，密码不落盘、不保留在页面上。
              if (els.password) els.password.value = '';
              if (els.account) els.account.value = account;
              showApp(masked, '登录成功，已连接 Zepp 账号。');
            } else if (response.code === 'invalid_session') {
              clearSessionAndShowLogin(response.message || INVALID_SESSION_ERROR);
            } else {
              showMessage(els.loginError, errorText(response), 'error');
            }
          },
          function () {
            if (state.destroyed || epoch !== state.epoch) return;
            showMessage(els.loginError, TRANSPORT_ERROR, 'error');
          }
        )
        .then(function () {
          if (state.destroyed || epoch !== state.epoch) return;
          setLoginLoading(false);
        });
    }

    function handleSubmitStep() {
      if (state.stepBusy || !state.loggedIn) return;

      var step = core.parseStep(els.stepNumber ? els.stepNumber.value : '');
      if (step === null) {
        showMessage(els.stepMessage, '请输入 1–98000 之间的整数步数', 'error');
        if (els.stepNumber) els.stepNumber.focus();
        return;
      }
      var token = sessionToken(state.session);
      if (!token) {
        clearSessionAndShowLogin(INVALID_SESSION_ERROR);
        return;
      }

      hideMessage(els.stepMessage);
      setStepLoading(true);

      rpc({ action: 'step', session: token, step: step })
        .then(
          function (response) {
            if (state.destroyed) return;
            if (response.ok === true) {
              var message = typeof response.message === 'string' && response.message.trim()
                ? response.message.trim()
                : '已设置 ' + step + ' 步';
              showMessage(els.stepMessage, message, 'success');
            } else if (response.code === 'invalid_session') {
              clearSessionAndShowLogin(response.message || INVALID_SESSION_ERROR);
            } else {
              showMessage(els.stepMessage, errorText(response), 'error');
            }
          },
          function () {
            if (state.destroyed) return;
            showMessage(els.stepMessage, TRANSPORT_ERROR, 'error');
          }
        )
        .then(function () {
          if (state.destroyed) return;
          setStepLoading(false);
        });
    }

    function handleLogout() {
      if (state.stepBusy || !state.loggedIn) return;

      var token = sessionToken(state.session);
      // 先本地退出，logout 请求失败/超时都不会把用户卡在已登录界面。
      state.epoch += 1;
      forgetSession();
      state.maskedAccount = '';
      if (els.maskedAccount) els.maskedAccount.textContent = '';
      if (els.account) els.account.value = '';
      if (els.password) els.password.value = '';
      showLogin('');
      setStepLoading(false);
      applyStep(20000, {});
      if (token) {
        rpc({ action: 'logout', session: token }).catch(function () {
          // 忽略退出请求错误：本地会话已经删除。
        });
      }
      if (els.account) els.account.focus();
    }

    function clearLoginError() {
      hideMessage(els.loginError);
    }

    function handleLoginKeydown(event) {
      if (event.key !== 'Enter') return;
      event.preventDefault();
      handleLogin(event);
    }

    function bindEvents() {
      // Tapp 页面沙箱没有 allow-forms，原生表单提交会被直接拦掉；登录改由
      // button click 和输入框 Enter 触发，不依赖 <form> 的 submit 事件。
      if (els.loginBtn) els.loginBtn.addEventListener('click', handleLogin);
      if (els.logoutBtn) els.logoutBtn.addEventListener('click', handleLogout);
      if (els.submitBtn) els.submitBtn.addEventListener('click', handleSubmitStep);
      if (els.stepSlider) els.stepSlider.addEventListener('input', onSliderInput);
      if (els.stepNumber) {
        els.stepNumber.addEventListener('input', onNumberInput);
        els.stepNumber.addEventListener('keydown', function (event) {
          if (event.key === 'Enter') {
            event.preventDefault();
            handleSubmitStep();
          }
        });
      }
      if (els.account) {
        els.account.addEventListener('input', clearLoginError);
        els.account.addEventListener('keydown', handleLoginKeydown);
      }
      if (els.password) {
        els.password.addEventListener('input', clearLoginError);
        els.password.addEventListener('keydown', handleLoginKeydown);
      }
      presetButtons.forEach(function (button) {
        button.addEventListener('click', onPresetClick);
      });
    }

    var tapp = getTapp();
    if (tapp && tapp.lifecycle && typeof tapp.lifecycle.onDestroy === 'function') {
      tapp.lifecycle.onDestroy(function () {
        state.destroyed = true;
        state.epoch += 1;
      });
    }

    // 先绑定事件，再发启动时的异步恢复请求。
    bindEvents();
    applyStep(20000, {});
    restoreSession();
  }

  boot();
})();
