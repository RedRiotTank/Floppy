import { createElement as h, useState } from 'react';
import { mountRoot } from '../settings/root';
import { ProfileFavourites, ProfileLibrary } from './ProfileLibrary';
import { rootStyle } from './rootStyle.web';

function readPalette() {
  const css = rootStyle();
  const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  return {
    surface: token('--color-surface', '#27272a'),
    surfaceStrong: token('--color-surface-strong', '#3f3f46'),
    surfaceMuted: token('--color-surface-muted', '#52525b'),
    border: token('--color-surface-border', '#3f3f46'),
    text: token('--color-text', '#fafafa'),
    textSecondary: token('--color-text-secondary', '#d4d4d8'),
    textMuted: token('--color-text-muted', '#a1a1aa'),
    accentStrong: token('--color-accent-strong', '#4f46e5'),
    link: token('--color-link', '#818cf8'),
    overlay: 'rgba(0, 0, 0, 0.6)',
  };
}

function Adapter({ props, component }) {
  const [palette] = useState(readPalette);
  return h(component, {
    ...props,
    palette,
    linkProps: entry => (entry.href ? { href: entry.href } : {}),
  });
}

export function mountProfileLibrary(host, props) {
  return mountRoot(host, h(Adapter, { props, component: ProfileLibrary }));
}

export function mountProfileFavourites(host, props) {
  return mountRoot(host, h(Adapter, { props, component: ProfileFavourites }));
}
