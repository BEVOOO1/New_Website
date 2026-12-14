'use strict';

(() => {
  const iconNames = new Set([
    'palette', 'video', 'audio-lines', 'code-xml', 'trophy', 'file-text',
    'chart-no-axes-column-increasing', 'user-round', 'log-out', 'menu',
    'trash', 'link', 'external-link', 'folder-open', 'tv', 'image', 'clock-3',
    'play', 'globe', 'heart-pulse', 'cpu', 'lightbulb', 'award', 'medal',
    'users', 'layers-2', 'file-up', 'star', 'check', 'plus', 'x', 'volume-2',
    'volume-x', 'arrow-left', 'arrow-right', 'arrow-up-right', 'highlighter',
    'circle-check', 'circle-question-mark', 'pause', 'skip-back', 'skip-forward',
  ]);
  const defaultIcon = 'code-xml';

  function resolve(name, fallback = defaultIcon) {
    if (typeof name === 'string' && iconNames.has(name)) return name;
    return iconNames.has(fallback) ? fallback : defaultIcon;
  }

  function render(name, fallback = defaultIcon, className = 'icon') {
    const classes = String(className).split(/\s+/).filter(value => /^[a-zA-Z0-9_-]+$/.test(value)).join(' ') || 'icon';
    const icon = resolve(name, fallback);
    return `<svg class="${classes}" aria-hidden="true" focusable="false"><use href="/icons.svg#${icon}"></use></svg>`;
  }

  window.PortfolioIcons = Object.freeze({ render, resolve });
})();
