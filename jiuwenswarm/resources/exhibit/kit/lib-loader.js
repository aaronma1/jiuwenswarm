(() => {
  if (window.__exhibitLoad) return;
  const LIBS = __LIBS__;
  const base = window.__exhibitLibBase;  // where the host serves the libraries from (set by the host before this runs)
  const loading = {};
  const add = (src, check) => new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = src;
    s.dataset.exhibitLib = "";  // the render check leaves its load errors to the kits, which report a real failure
    s.onload = () => (check() ? resolve(check()) : reject(new Error("didn't load")));
    s.onerror = () => { s.remove(); reject(new Error("couldn't be downloaded")); };
    document.head.appendChild(s);
  });
  window.__exhibitLoad = (name, check) => {
    if (check()) return Promise.resolve(check());
    const lib = LIBS[name];
    return loading[name] || (loading[name] = base ? add(base + lib.file, check) : Promise.reject(new Error("no library location")));
  };
})();