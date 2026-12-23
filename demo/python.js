// Runs this repository's own Python files in the browser.
//
// Pyodide is CPython compiled to WebAssembly. This loads it from a CDN, copies
// the project's files into its in-memory file system, and hands it back. The
// page then imports the same modules the command line uses, so the demo cannot
// drift away from the real code.
const VERSION = '314.0.8';
const CDN = `https://cdn.jsdelivr.net/pyodide/v${VERSION}/full/`;

export async function startPython({ files, packages = [], onStatus = () => {} }) {
  onStatus('Starting Python. The first visit takes a few seconds.');
  const { loadPyodide } = await import(`${CDN}pyodide.mjs`);
  const [python, ...sources] = await Promise.all([
    loadPyodide({ indexURL: CDN }),
    ...files.map(async (path) => {
      const response = await fetch(path);
      if (!response.ok) throw new Error(`${path}: ${response.status}`);
      return [path, new Uint8Array(await response.arrayBuffer())];
    }),
  ]);
  if (packages.length) {
    onStatus(`Loading ${packages.join(' and ')}.`);
    await python.loadPackage(packages);
  }
  for (const [path, bytes] of sources) {
    const folder = path.split('/').slice(0, -1).join('/');
    if (folder) python.FS.mkdirTree(folder);
    python.FS.writeFile(path, bytes);
  }
  python.runPython('import sys, os; sys.path.insert(0, os.getcwd())');
  onStatus('');
  return python;
}

/** The last line of a Python traceback without the exception's class name. */
export function reason(error) {
  const lines = String(error.message ?? error).trim().split('\n');
  return lines.at(-1).replace(/^[\w.]+: /, '');
}
