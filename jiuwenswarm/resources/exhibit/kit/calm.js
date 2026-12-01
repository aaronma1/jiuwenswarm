(() => {
  window.__exhibitCalm = true;  // the chart kit draws without animation too
  const style = document.createElement("style");
  style.textContent = "*,*::before,*::after{animation:none!important;transition:none!important}";
  (document.head || document.documentElement).appendChild(style);
  const calm = (lib) => {
    try {
      if (lib && lib.defaults) { lib.defaults.animation = false; lib.defaults.animations = false; }
    } catch (err) {}
    return lib;
  };
  let chart;
  try {
    Object.defineProperty(window, "Chart", { configurable: true, get: () => chart, set: (lib) => { chart = calm(lib); } });
  } catch (err) {}
})();