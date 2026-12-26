/// <reference path="./types/tapp-sdk.d.ts" />
/* Shared helpers for the 步数助手 Tapp. */

var MIN_STEP = 1;
var MAX_STEP = 98000;
var SLIDER_MIN = 1000;
var SLIDER_MAX = 98000;

function parseStep(raw) {
  var text = String(raw == null ? '' : raw).trim();
  if (!/^[0-9]{1,6}$/.test(text)) {
    return null;
  }
  var value = Number(text);
  if (!isFinite(value) || Math.floor(value) !== value || value < MIN_STEP || value > MAX_STEP) {
    return null;
  }
  return value;
}

function sliderValueFor(value) {
  var rounded = Math.round(value / 1000) * 1000;
  if (rounded < SLIDER_MIN) {
    return SLIDER_MIN;
  }
  if (rounded > SLIDER_MAX) {
    return SLIDER_MAX;
  }
  return rounded;
}

function maskAccount(raw) {
  var value = String(raw == null ? '' : raw).trim();
  if (!value) {
    return '已登录账号';
  }

  var at = value.indexOf('@');
  if (at > 0) {
    var local = value.slice(0, at);
    var domain = value.slice(at + 1);
    var shown = local.length <= 2 ? local.charAt(0) : local.slice(0, 2);
    return shown + '***@' + domain;
  }

  var digits = value.replace(/[^\d]/g, '');
  if (/^1[3-9]\d{9}$/.test(digits)) {
    return digits.slice(0, 3) + '****' + digits.slice(-4);
  }
  if (digits.length > 6) {
    return digits.slice(0, 3) + '****' + digits.slice(-4);
  }

  if (value.length <= 2) {
    return value;
  }
  return value.slice(0, 2) + '***' + value.slice(-2);
}

module.exports = {
  appName: '步数助手',
  parseStep: parseStep,
  sliderValueFor: sliderValueFor,
  maskAccount: maskAccount,
};
