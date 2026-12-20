import { createElement as h, useState } from 'react';
import { mountRoot } from '../settings/root';
import { ProfileShowcaseSearch } from './ProfileShowcaseSearch';
import { rootStyle } from './rootStyle.web';

function readPalette() {
  const css = rootStyle();
  const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  return {
    surface: token('--color-surface', '#27272a'),
    surfaceStrong: token('--color-surface-strong', '#3f3f46'),
    surfaceMuted: token('--color-surface-muted', '#52525b'),
    border: token('--color-surface-border', '#3f3f46'),
    fieldBorder: token('--color-surface-border', '#3f3f46'),
    inputBackground: token('--color-surface-strong', '#3f3f46'),
    text: token('--color-text', '#fafafa'),
    textSecondary: token('--color-text-secondary', '#d4d4d8'),
    textMuted: token('--color-text-muted', '#a1a1aa'),
    accentStrong: token('--color-accent-strong', '#4f46e5'),
    danger: token('--color-error-text', '#f87171'),
  };
}

function normalize(value) {
  return String(value || '')
    .toLocaleLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .trim();
}

function filterShowcase(host, query) {
  const scope = host.closest('form') || document;
  const needle = normalize(query);
  let visibleGroups = 0;
  scope.querySelectorAll('[data-showcase-group]').forEach(group => {
    let visibleEntries = 0;
    group.querySelectorAll('[data-showcase-entry]').forEach(entry => {
      const title = entry.dataset.showcaseTitle || entry.textContent || '';
      const matches = !needle || normalize(title).includes(needle);
      entry.style.display = matches ? '' : 'none';
      if (matches) visibleEntries += 1;
    });
    const hideGroup = Boolean(needle) && visibleEntries === 0;
    group.style.display = hideGroup ? 'none' : '';
    if (!hideGroup) visibleGroups += 1;
  });
  const empty = scope.querySelector('[data-showcase-search-empty]');
  if (empty) empty.style.display = Boolean(needle) && visibleGroups === 0 ? '' : 'none';
}

function Adapter({ host, props }) {
  const [palette] = useState(readPalette);
  return h(ProfileShowcaseSearch, {
    ...props,
    palette,
    onChangeText: query => filterShowcase(host, query),
  });
}

export function mountProfileShowcaseSearch(host, props) {
  return mountRoot(host, h(Adapter, { host, props }));
}
