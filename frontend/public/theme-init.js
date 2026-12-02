// Sets <html data-theme> from the saved choice before the app renders. Light is the default (owner, 2026-12-01).
(function () {
  var theme = 'light';
  try {
    if (window.localStorage.getItem('socialboard-theme') === 'dark') theme = 'dark';
  } catch (e) {
    /* storage unavailable: keep the default */
  }
  document.documentElement.setAttribute('data-theme', theme);
})();
