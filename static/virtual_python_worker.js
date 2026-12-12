/* KALYTRON Learning browser-side Python runtime. User code stays on the device. */
importScripts('https://cdn.jsdelivr.net/pyodide/v0.27.8/full/pyodide.js');

let runtimePromise = null;
let runtime = null;

async function getRuntime() {
  if (!runtimePromise) {
    runtimePromise = loadPyodide().then((instance) => {
      runtime = instance;
      return instance;
    });
  }
  return runtimePromise;
}

self.onmessage = async (event) => {
  const data = event.data || {};
  if (data.type === 'init') {
    try {
      await getRuntime();
      self.postMessage({ type: 'ready' });
    } catch (error) {
      self.postMessage({ type: 'runtime_error', error: String(error) });
    }
    return;
  }
  if (data.type !== 'run') return;

  let stdout = '';
  let stderr = '';
  try {
    const py = await getRuntime();
    const lines = String(data.stdin || '').replace(/\r/g, '').split('\n');
    const inputLinesProxy = py.toPy(lines);
    py.globals.set('__kalytron_input_lines', inputLinesProxy);
    py.runPython(`
import builtins as __kalytron_builtins
__kalytron_input_iter = iter(__kalytron_input_lines)
__kalytron_builtins.input = lambda prompt='': next(__kalytron_input_iter, '')
`);
    py.setStdout({ batched: (value) => { stdout += String(value) + '\n'; } });
    py.setStderr({ batched: (value) => { stderr += String(value) + '\n'; } });
    try {
      await py.runPythonAsync(String(data.code || ''));
      self.postMessage({ type: 'result', ok: true, stdout: stdout.trimEnd(), stderr: stderr.trimEnd() });
    } finally {
      py.runPython('__kalytron_input_iter = None; __kalytron_input_lines = None');
      inputLinesProxy.destroy();
    }
  } catch (error) {
    self.postMessage({ type: 'result', ok: false, stdout: stdout.trimEnd(), stderr: (stderr ? stderr + '\n' : '') + String(error) });
  }
};
