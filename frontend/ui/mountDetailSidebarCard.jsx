import React, { useEffect, useMemo, useState } from 'react';
import { useWindowDimensions } from 'react-native';
import { mountRoot } from '../settings/root';
import { actionIcons } from './actionIcons';
import { RowGroup, GroupedRow, GroupHeading } from './GroupedRows';
import { palette } from './mountCollectionCopyFields';
import { DetailGameGroups, DetailGenres, DetailMetadata, DetailStudios, DetailWatchProviders } from './DetailSecondary';
import { detailSecondaryModel } from './detailSecondaryModel';

// The legacy CSS hides promoted facts and the genre card once the hero carousel shows them.
const CAROUSEL_ACTIVE = '.detail-carousel-grid:has(#detail-carousel-wrap:not(:empty))';
function carouselActive() {
  try { return !!document.querySelector(CAROUSEL_ACTIVE); } catch { return false; }
}

function useCarouselActive() {
  const [active, setActive] = useState(carouselActive);
  useEffect(() => {
    const wrap = document.getElementById('detail-carousel-wrap');
    if (!wrap) return undefined;
    const observer = new MutationObserver(() => setActive(carouselActive()));
    observer.observe(wrap, { childList: true });
    return () => observer.disconnect();
  }, []);
  return active;
}

function openLink(href) {
  if (/^https?:\/\//i.test(href) && new URL(href).origin !== window.location.origin) window.open(href, '_blank', 'noopener');
  else window.location.assign(href);
}

function CollectionProgress({ initial, palette }) {
  const [progress, setProgress] = useState(initial);
  useEffect(() => {
    setProgress(initial);
  }, [initial]);
  useEffect(() => {
    if (!initial) return undefined;
    const onUpdate = event => {
      const detail = event.detail || {};
      const isSeason = initial.mediaType === 'season';
      const matches = isSeason
        ? Number(detail.id) === Number(initial.instanceId)
        : Number(detail.tv_id) === Number(initial.instanceId);
      if (!matches) return;
      const next = isSeason ? detail.season : detail.tv;
      if (!next || next.watched == null || next.total == null) return;
      setProgress(current => ({
        ...current,
        watched: next.watched,
        total: next.total,
        percent: next.percent ?? (next.total ? Math.round(next.watched / next.total * 100) : 0),
      }));
    };
    window.addEventListener('detail-progress-updated', onUpdate);
    return () => window.removeEventListener('detail-progress-updated', onUpdate);
  }, [initial]);
  if (!progress) return null;
  const percent = Math.max(0, Math.min(100, Number(progress.percent) || 0));
  return <div className="detail-collection-progress bg-[var(--color-surface)] p-4 rounded-lg text-left"
    data-collection-progress
    data-collection-progress-media={progress.mediaType}
    data-collection-progress-id={progress.instanceId}
    data-collection-progress-tv={progress.tvId}>
    <div className="flex items-baseline justify-between gap-2">
      <span className="text-xs font-semibold uppercase tracking-wide text-[var(--color-text-muted)]">Your Progress</span>
      <span className="text-sm font-medium text-[var(--color-text-secondary)]" data-collection-progress-text>{`${progress.watched}/${progress.total} episodes`}</span>
    </div>
    <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-[var(--color-surface-muted)]"
      role="progressbar" aria-label="Your Progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow={percent}
      data-collection-progress-bar>
      <div className="h-full rounded-full bg-emerald-500" style={{ width: `${percent}%` }} data-collection-progress-fill />
    </div>
  </div>;
}

function Card({ props }) {
  const { width } = useWindowDimensions();
  const carousel = useCarouselActive();
  const model = useMemo(() => detailSecondaryModel(props.payload), [props.payload]);
  const titles = props.payload.titles || {};
  const wide = width >= 768;
  const promoted = carousel && width >= 600 && model.promoted?.length > 0;
  const common = { palette, variant: 'web', onOpenLink: openLink };
  switch (props.kind) {
    case 'heading':
      return <GroupHeading title={props.title} palette={palette} variant="web" />;
    case 'details': {
      const providers = model.watchProviderRegion !== 'UNSET' && Array.isArray(model.watchProviders)
        ? <DetailWatchProviders providers={model.watchProviders} region={model.watchProviderRegion}
          title={model.labels?.streaming} emptyLabel={model.labels?.noWatchProviders} palette={palette} variant="web" /> : null;
      return <DetailMetadata facts={model.facts} title={model.labels?.details} emptyLabel={model.labels?.noDetails}
        promoted={promoted} collectedPlatforms={props.payload.collected_platforms || []} platformCounts={model.platformCounts} {...common}>{wide ? providers : null}</DetailMetadata>;
    }
    case 'genres':
      // The genres move into the hero's tooltip when the carousel is active (wide, signed in).
      return carousel && wide && !model.publicView ? null : <DetailGenres genres={model.genres} title={titles.genres} {...common} />;
    case 'studios':
      return <DetailStudios studios={model.studios} title={titles.studios} {...common} />;
    case 'game_groups':
      return <DetailGameGroups franchises={model.franchises} collections={model.collections}
        franchiseTitle={model.labels?.franchises} collectionTitle={model.labels?.series || model.labels?.collections} {...common} />;
    case 'collection':
      return <CollectionProgress initial={props.payload.collection_progress} palette={palette} />;
    default:
      return null;
  }
}

// The Django wrapper's class hooks drive the legacy hiding rules, which the React card now owns.
const LEGACY_HOOKS = ['detail-sidebar-details', 'detail-sidebar-genres--in-tooltip'];

export function mountDetailSidebarCard(host, props) {
  const wrapper = host.parentElement;
  const hooks = LEGACY_HOOKS.filter(name => wrapper?.classList.contains(name));
  hooks.forEach(name => wrapper.classList.remove(name));
  // The replaced headings carried the gap between sidebar cards (mt-6).
  const spaced = ['genres', 'studios', 'game_groups'].includes(props.kind);
  if (spaced) host.style.marginTop = '1.5rem';
  const dispose = mountRoot(host, <Card props={props} />);
  return () => { dispose(); hooks.forEach(name => wrapper.classList.add(name)); if (spaced) host.style.marginTop = ''; };
}
