window.__ModuleLoader__.load({
  id: '@local/dsh-surfer-vcd',
  factory(require) {
    const React = require('react');
    const h = React.createElement;

    const NS = 'surfer-vcd';
    const OPEN_ROUTE = '/api/surfer-vcd/open';
    const ERROR_KEYS = {
      EMPTY_PATH: 'error.invalidPath',
      INVALID_PATH: 'error.invalidPath',
      NOT_VCD: 'error.notVcd',
      NOT_FOUND: 'error.notFound',
      NOT_FILE: 'error.notFile',
      SURFER_NOT_FOUND: 'error.missing',
      LAUNCH_FAILED: 'error.launch',
      TIMEOUT: 'error.launch',
    };
    const zh = {
      'action.open': '在 Surfer 中打开',
      'action.opening': '正在打开 Surfer…',
      'action.opened': 'Surfer 已启动',
      'action.retry': '重试',
      'tooltip.open': '在本地 Surfer 波形查看器中打开',
      'tooltip.opening': '正在启动 Surfer 波形查看器',
      'tooltip.opened': 'Surfer 已启动，文件将在其中打开',
      'error.invalidPath': '文件路径无效或无法访问',
      'error.notVcd': '只能打开 .vcd 文件',
      'error.notFound': '文件不存在或已被移除',
      'error.notFile': '该路径不是文件',
      'error.missing': '未找到 Surfer，请检查安装位置',
      'error.launch': '无法启动 Surfer，请重试',
      'error.unknown': '无法打开文件，请重试',
    };
    const en = {
      'action.open': 'Open in Surfer',
      'action.opening': 'Opening in Surfer…',
      'action.opened': 'Surfer launched',
      'action.retry': 'Retry',
      'tooltip.open': 'Open in the local Surfer waveform viewer',
      'tooltip.opening': 'Starting the Surfer waveform viewer',
      'tooltip.opened': 'Surfer was launched and will open the file',
      'error.invalidPath': 'The file path is invalid or cannot be accessed',
      'error.notVcd': 'Only .vcd files can be opened',
      'error.notFound': 'The file does not exist or was removed',
      'error.notFile': 'This path is not a file',
      'error.missing': 'Surfer was not found. Check its installation.',
      'error.launch': 'Could not launch Surfer. Try again.',
      'error.unknown': 'Could not open the file. Try again.',
    };
    const CSS = [
      '.dsh-surfer-vcd-action { display: inline-flex; align-items: center; gap: 6px; min-width: 0; flex: none; align-self: center; font-family: var(--dsw-font-family); }',
      '.dsh-surfer-vcd-button { box-sizing: border-box; display: inline-flex; align-items: center; justify-content: center; gap: 4px; height: 24px; padding: 3px 6px; border: 0.5px solid var(--dsw-alias-border-l4); border-radius: var(--dsw-radius-sm); background: none; color: var(--dsw-alias-label-primary); font: inherit; font-size: 11px; line-height: 16px; white-space: nowrap; cursor: pointer; }',
      '@media (hover: hover) { .dsh-surfer-vcd-button:hover:not(:disabled) { background: var(--dsw-alias-interactive-bg-hover); } }',
      '.dsh-surfer-vcd-button:focus-visible { background: var(--dsw-alias-interactive-bg-hover); }',
      '.dsh-surfer-vcd-button:disabled { cursor: default; opacity: 0.7; }',
      '.dsh-surfer-vcd-error { max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 11px; line-height: 16px; color: var(--dsw-alias-label-secondary); }',
    ].join('\n');

    function WaveIcon({ size = 14 } = {}) {
      return h('svg', {
        width: size,
        height: size,
        viewBox: '0 0 16 16',
        fill: 'none',
        'aria-hidden': true,
        focusable: false,
        style: { display: 'block', flex: 'none' },
      }, h('path', {
        d: 'M1 8h2.2l1.2-4.2 2.1 8.4 1.7-6 1.3 4 1-2.2H15',
        stroke: 'currentColor',
        strokeWidth: 1.4,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
      }));
    }

    async function requestOpen(absolutePath, signal) {
      const response = await fetch(OPEN_ROUTE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: absolutePath }),
        signal,
      });
      let body = null;
      try {
        body = await response.json();
      } catch {
        // Use the localized fallback when the Host did not return JSON.
      }
      if (!response.ok || !body || body.ok !== true) {
        const error = new Error(body && typeof body.error === 'string' ? body.error : `HTTP ${response.status}`);
        error.code = body && typeof body.code === 'string' ? body.code : undefined;
        throw error;
      }
      return body;
    }

    function localizeError(t, code) {
      return t(ERROR_KEYS[code] ?? 'error.unknown');
    }

    async function openFromSidebar(path, fail, t) {
      try {
        await requestOpen(path);
      } catch (error) {
        fail(localizeError(t, error && error.code));
      }
    }

    function SurferVcdAction(props) {
      const t = props.t;
      const absolutePath = typeof props.absolutePath === 'string' ? props.absolutePath : '';
      const isVcd = /\.vcd$/i.test(absolutePath);
      const [status, setStatus] = React.useState('idle');
      const [detail, setDetail] = React.useState('');
      const aliveRef = React.useRef(true);
      const busyRef = React.useRef(false);
      const abortRef = React.useRef(null);
      const timerRef = React.useRef(null);

      React.useEffect(() => {
        aliveRef.current = true;
        busyRef.current = false;
        if (abortRef.current) abortRef.current.abort();
        abortRef.current = null;
        if (timerRef.current !== null) {
          clearTimeout(timerRef.current);
          timerRef.current = null;
        }
        setStatus('idle');
        setDetail('');
        return () => {
          aliveRef.current = false;
          if (abortRef.current) abortRef.current.abort();
          abortRef.current = null;
          if (timerRef.current !== null) {
            clearTimeout(timerRef.current);
            timerRef.current = null;
          }
        };
      }, [absolutePath]);

      if (!isVcd) return null;

      const open = async () => {
        if (busyRef.current) return;
        busyRef.current = true;
        if (timerRef.current !== null) {
          clearTimeout(timerRef.current);
          timerRef.current = null;
        }
        setDetail('');
        setStatus('opening');

        const controller = new AbortController();
        abortRef.current = controller;
        const timeout = setTimeout(() => {
          if (abortRef.current === controller) controller.abort();
        }, 15000);

        try {
          await requestOpen(absolutePath, controller.signal);
          if (abortRef.current !== controller || !aliveRef.current) return;
          setStatus('opened');
          timerRef.current = setTimeout(() => {
            if (aliveRef.current && abortRef.current === null) {
              setStatus('idle');
              timerRef.current = null;
            }
          }, 2400);
        } catch (error) {
          if (abortRef.current !== controller) return;
          if (controller.signal.aborted) {
            setStatus('error');
            setDetail(localizeError(t, 'TIMEOUT'));
            return;
          }
          if (!aliveRef.current) return;
          setStatus('error');
          setDetail(localizeError(t, error && error.code));
        } finally {
          clearTimeout(timeout);
          if (abortRef.current === controller) {
            abortRef.current = null;
            busyRef.current = false;
          }
        }
      };

      let label = t('action.open');
      let tooltip = t('tooltip.open');
      if (status === 'opening') {
        label = t('action.opening');
        tooltip = t('tooltip.opening');
      } else if (status === 'opened') {
        label = t('action.opened');
        tooltip = t('tooltip.opened');
      } else if (status === 'error') {
        label = t('action.retry');
        tooltip = detail;
      }

      return h(React.Fragment, null,
        h('style', { key: 'styles' }, CSS),
        h('span', {
          key: 'action',
          className: 'dsh-surfer-vcd-action',
          'data-dsh-surfer-vcd': '',
          'data-status': status,
        },
        h('button', {
          type: 'button',
          className: 'dsh-surfer-vcd-button',
          disabled: status === 'opening',
          title: tooltip,
          'aria-busy': status === 'opening' ? 'true' : undefined,
          onClick: () => { void open(); },
        }, h(WaveIcon), label),
        status === 'error' && detail
          ? h('span', {
            className: 'dsh-surfer-vcd-error',
            role: 'alert',
            title: detail,
          }, detail)
          : null));
    }

    return {
      inject: ['slots', 'locale'],
      apply(ctx) {
        ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'surfer-vcd: dictionaries');
        ctx.slots.inject('sidebar.right.tab.document.actions', () => ctx.slots.register({
          name: 'sidebar.right.tab.document.actions',
          id: 'surfer-vcd',
          locale: NS,
        }, SurferVcdAction));

        // dsh-better-sidebar replaces the stock document preview, so expose the
        // same action through its public registry when that plugin is present.
        // ctx.inject is optional: on stock DSH the stock slot above is enough.
        ctx.effect(() => {
          const seat = ctx.inject(['betterSidebar'], (injected) => {
            const sidebar = injected.get('betterSidebar');
            if (!sidebar) return;
            const t = injected.locale.bind(NS);
            const disposers = [
              sidebar.registerTabAction({
                id: 'surfer-vcd:open-tab',
                label: () => t('action.open'),
                title: () => t('tooltip.open'),
                icon: size => h(WaveIcon, { size }),
                order: 20,
                when: context => !context.isDir && /\.vcd$/i.test(context.path),
                run: context => openFromSidebar(context.path, context.fail, t),
              }),
              sidebar.registerFileAction({
                id: 'surfer-vcd:open-file',
                label: () => t('action.open'),
                icon: size => h(WaveIcon, { size }),
                order: 20,
                row: true,
                when: row => !row.isDir && /\.vcd$/i.test(row.path),
                run: context => openFromSidebar(context.path, context.fail, t),
              }),
            ];
            return () => {
              for (const dispose of disposers.reverse()) dispose();
            };
          });
          return () => { void seat?.dispose?.(); };
        }, 'surfer-vcd: better-sidebar actions');
      },
    };
  },
});
