(() => {
  if (window.__kalytronVirtualLabReady) return;
  window.__kalytronVirtualLabReady = true;

  const C_STARTER = '#include <stdio.h>\n\nint main(void) {\n    printf("Bonjour KALYTRON !\\n");\n    return 0;\n}\n';
  const PY_STARTER = 'nom = input("Ton prénom : ")\nprint("Bonjour", nom, "! Bienvenue dans KALYTRON.")\n';
  const PYODIDE_NOTE = 'Python se lance dans un environnement WebAssembly sur ton appareil.';
  const $ = (root, selector) => root.querySelector(selector);

  function initLab(root) {
    if (root.dataset.initialized === '1') return;
    root.dataset.initialized = '1';
    const openButton = $(root, '[data-vlab-open]');
    const panel = $(root, '[data-vlab-window]');
    const closeButton = $(root, '[data-vlab-close]');
    const expandButton = $(root, '[data-vlab-expand]');
    const editor = $(root, '[data-vlab-editor]');
    const stdin = $(root, '[data-vlab-stdin]');
    const output = $(root, '[data-vlab-output]');
    const status = $(root, '[data-vlab-status]');
    const filename = $(root, '[data-vlab-filename]');
    const meta = $(root, '[data-vlab-result-meta]');
    const runButton = $(root, '[data-vlab-run]');
    const clearButton = $(root, '[data-vlab-clear]');
    const downloadButton = $(root, '[data-vlab-download]');
    const workerUrl = root.dataset.pythonWorkerUrl;
    const runUrl = root.dataset.runUrl;
    const statusUrlTemplate = root.dataset.statusUrlTemplate;
    const roomKey = String(root.dataset.roomKey || 'room').replace(/[^a-z0-9_-]/gi, '-').slice(0, 80);
    const userId = String(root.dataset.userId || '0');
    const storageKey = (language) => `kalytron-code:${userId}:${roomKey}:${language}`;

    let language = 'c';
    let worker = null;
    let workerReady = null;
    let workerTask = null;
    let runInProgress = false;
    let saveHandle = null;
    let latestCode = C_STARTER;

    function setStatus(value) {
      if (status) status.textContent = value;
    }
    function showOutput(value) {
      if (output) output.textContent = value || '(Aucune sortie)';
    }
    function setBusy(value) {
      runInProgress = value;
      if (runButton) runButton.disabled = value;
      if (clearButton) clearButton.disabled = value;
    }
    function saveDraft() {
      try {
        localStorage.setItem(storageKey(language), editor.value);
        localStorage.setItem(storageKey(language) + ':stdin', stdin.value);
      } catch (_) {
        setStatus('Sauvegarde locale indisponible');
      }
    }
    function loadDraft(nextLanguage) {
      language = nextLanguage;
      let saved = '';
      let savedStdin = '';
      try {
        saved = localStorage.getItem(storageKey(language)) || '';
        savedStdin = localStorage.getItem(storageKey(language) + ':stdin') || '';
      } catch (_) {}
      editor.value = saved || (language === 'c' ? C_STARTER : PY_STARTER);
      stdin.value = savedStdin;
      filename.textContent = language === 'c' ? 'main.c' : 'main.py';
      root.querySelectorAll('[data-vlab-language]').forEach((button) => {
        const active = button.dataset.vlabLanguage === language;
        button.classList.toggle('is-active', active);
        button.setAttribute('aria-selected', String(active));
      });
      const note = $(root, '[data-vlab-footnote]');
      if (note) note.textContent = language === 'python'
        ? `${PYODIDE_NOTE} Le code Python n’est pas envoyé au serveur KALYTRON.`
        : 'Le C est compilé dans un environnement distant isolé. Le code et l’entrée sont envoyés au service de compilation ; ne saisis pas de secrets.';
      showOutput('Prêt. Écris un programme puis sélectionne « Exécuter ».');
      meta.textContent = '';
      setStatus('Prêt');
    }

    function setWindowOpen(isOpen) {
      panel.hidden = !isOpen;
      openButton.setAttribute('aria-expanded', String(isOpen));
      if (isOpen) editor.focus();
    }
    openButton.addEventListener('click', () => setWindowOpen(panel.hidden));
    closeButton.addEventListener('click', () => setWindowOpen(false));
    expandButton.addEventListener('click', () => {
      const expanded = panel.classList.toggle('is-expanded');
      expandButton.textContent = expanded ? '↙' : '↗';
      expandButton.setAttribute('aria-label', expanded ? 'Réduire la fenêtre' : 'Agrandir la fenêtre');
    });
    root.querySelectorAll('[data-vlab-language]').forEach((button) => {
      button.addEventListener('click', () => {
        if (runInProgress || button.dataset.vlabLanguage === language) return;
        saveDraft();
        loadDraft(button.dataset.vlabLanguage);
      });
    });
    editor.addEventListener('input', () => {
      setStatus('Brouillon modifié');
      clearTimeout(saveHandle);
      saveHandle = setTimeout(saveDraft, 250);
    });
    stdin.addEventListener('input', saveDraft);

    function destroyWorker() {
      if (workerTask && workerTask.timer) clearTimeout(workerTask.timer);
      if (workerTask && workerTask.reject) workerTask.reject(new Error('Exécution interrompue.'));
      workerTask = null;
      if (worker) worker.terminate();
      worker = null;
      workerReady = null;
    }

    function ensureWorker() {
      if (workerReady) return workerReady;
      workerReady = new Promise((resolve, reject) => {
        try {
          worker = new Worker(workerUrl);
          worker.onmessage = (event) => {
            const data = event.data || {};
            if (data.type === 'ready') {
              setStatus('Python prêt');
              resolve();
              return;
            }
            if (data.type === 'runtime_error') {
              reject(new Error(data.error || 'Impossible de charger Python.'));
              destroyWorker();
              return;
            }
            if (data.type === 'result' && workerTask) {
              const task = workerTask;
              workerTask = null;
              clearTimeout(task.timer);
              task.resolve(data);
            }
          };
          worker.onerror = (event) => {
            const error = new Error(event.message || 'Le moteur Python a rencontré une erreur.');
            if (workerTask) {
              const task = workerTask;
              workerTask = null;
              clearTimeout(task.timer);
              task.reject(error);
            }
            reject(error);
            destroyWorker();
          };
          worker.postMessage({ type: 'init' });
        } catch (error) {
          reject(error);
          destroyWorker();
        }
      });
      return workerReady;
    }

    async function runPython() {
      setStatus('Chargement de Python…');
      showOutput('Chargement de l’environnement Python (premier lancement plus long)…');
      await ensureWorker();
      setStatus('Exécution Python…');
      const result = await new Promise((resolve, reject) => {
        workerTask = { resolve, reject, timer: setTimeout(() => {
          destroyWorker();
          reject(new Error('Temps dépassé : exécution arrêtée après 10 secondes.'));
        }, 10000) };
        worker.postMessage({ type: 'run', code: editor.value, stdin: stdin.value });
      });
      showOutput([result.stdout, result.stderr ? `ERREUR\n${result.stderr}` : ''].filter(Boolean).join('\n\n'));
      setStatus(result.ok ? 'Exécution terminée' : 'Erreur Python');
      meta.textContent = 'Exécution locale';
    }

    async function runC() {
      setStatus('Envoi au compilateur…');
      showOutput('Compilation et exécution du programme C…');
      const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
      const response = await fetch(runUrl, {
        method: 'POST',
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRFToken': csrf },
        body: JSON.stringify({ language: 'c', code: editor.value, stdin: stdin.value, _csrf: csrf })
      });
      const created = await response.json().catch(() => ({}));
      if (!response.ok || !created.ok || !created.token) throw new Error(created.error || 'Impossible de démarrer la compilation C.');
      setStatus('Compilation en file d’attente…');
      const url = statusUrlTemplate.replace('TOKEN_PLACEHOLDER', encodeURIComponent(created.token));
      const startedAt = Date.now();
      while (Date.now() - startedAt < 22000) {
        await new Promise((resolve) => setTimeout(resolve, 650));
        const pollResponse = await fetch(url, { credentials: 'same-origin', cache: 'no-store', headers: { 'Accept': 'application/json' } });
        const poll = await pollResponse.json().catch(() => ({}));
        if (!pollResponse.ok || !poll.ok) throw new Error(poll.error || 'Le résultat de compilation n’est pas disponible.');
        if (poll.finished) {
          const chunks = [poll.stdout, poll.stderr ? `ERREUR\n${poll.stderr}` : '', poll.compile_output ? `COMPILATION\n${poll.compile_output}` : '', poll.message ? `INFORMATION\n${poll.message}` : ''].filter(Boolean);
          showOutput(chunks.join('\n\n') || poll.status || '(Aucune sortie)');
          setStatus(poll.status || 'Terminé');
          meta.textContent = [poll.time ? `${poll.time} s` : '', poll.memory ? `${poll.memory} Ko` : ''].filter(Boolean).join(' · ');
          return;
        }
        setStatus(poll.status || 'Exécution en cours…');
      }
      throw new Error('Le compilateur met trop de temps à répondre. Vérifie à nouveau dans quelques instants.');
    }

    runButton.addEventListener('click', async () => {
      if (runInProgress) return;
      if (!editor.value.trim()) { showOutput('Écris d’abord un programme.'); return; }
      saveDraft();
      setBusy(true);
      try {
        await (language === 'python' ? runPython() : runC());
      } catch (error) {
        showOutput(String(error.message || error));
        setStatus('Exécution impossible');
      } finally {
        setBusy(false);
        saveDraft();
      }
    });
    clearButton.addEventListener('click', () => { showOutput(''); meta.textContent = ''; setStatus('Sortie effacée'); });
    downloadButton.addEventListener('click', () => {
      const ext = language === 'c' ? 'c' : 'py';
      const blob = new Blob([editor.value], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = language === 'c' ? 'kalytron-main.c' : 'kalytron-main.py';
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    });
    loadDraft('c');
  }

  document.querySelectorAll('[data-virtual-lab]').forEach(initLab);
})();
