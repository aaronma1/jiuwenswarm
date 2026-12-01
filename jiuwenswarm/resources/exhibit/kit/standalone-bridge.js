(() => {
  const values = __DATA__;
  const copy = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));
  window.exhibit = {
    get: async (key) => copy(values[key]),
    set: async (key, value) => { values[key] = copy(value); },
    remove: async (key) => { delete values[key]; },
    all: async () => copy(values),
    clear: async () => { for (const key of Object.keys(values)) delete values[key]; },
  };
})();