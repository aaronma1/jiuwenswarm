(() => {
  let count = 0;
  const pending = new Map();
  addEventListener("message", (event) => {
    if (event.source !== parent) return;
    const m = event.data;
    if (m && m.channel === "exhibit-print") { print(); return; }  // Export > PDF, when no browser was found to make it
    if (!m || m.channel !== "exhibit" || !pending.has(m.reqId)) return;
    const p = pending.get(m.reqId);
    pending.delete(m.reqId);
    m.ok ? p.resolve(m.value) : p.reject(new Error(m.error));
  });
  function call(op, key, value) {
    return new Promise((resolve, reject) => {
      if (parent === window) {
        reject(new Error("Open this exhibit from its Exhibit link to save data."));
        return;
      }
      const reqId = "r" + (++count) + Math.random().toString(36).slice(2);
      pending.set(reqId, { resolve, reject });
      parent.postMessage({ channel: "exhibit", reqId, op, key, value }, "*");
    });
  }
  window.exhibit = {
    get: (key) => call("get", key),
    set: (key, value) => call("set", key, value),
    remove: (key) => call("delete", key),
    all: () => call("all"),
    clear: () => call("clear"),
  };
})();