import React, { useState } from 'react';
import { Image, Pressable, StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { Dialog } from './controls/Dialog';

const DEFAULT_LABELS = {
  rating: 'Rating',
  review: 'Review',
  noRating: 'No rating',
  noReview: 'No review',
  spoiler: 'This review contains spoilers.',
  openEntry: 'Open entry',
  close: 'Close',
  expand: 'Expand section',
  collapse: 'Collapse section',
};

const DEFAULT_PALETTE = {
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accentStrong: '#4f46e5',
  link: '#818cf8',
  overlay: 'rgba(0, 0, 0, 0.6)',
};

function LibrarySection({ section, palette, labels, onOpen }) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState('Completed');
  const [gridWidth, setGridWidth] = useState(0);
  const active = section.statuses.find(item => item.value === status)
    || section.statuses[0];
  const columns = gridWidth >= 900 ? 7 : gridWidth >= 650 ? 5 : gridWidth >= 480 ? 4 : gridWidth >= 340 ? 3 : 2;
  const itemWidth = gridWidth ? Math.floor((gridWidth - 12 * (columns - 1)) / columns) : 148;
  const toggleLabel = `${open ? labels.collapse : labels.expand}: ${section.label}`;
  return <View style={[styles.section, { backgroundColor: palette.surface, borderColor: palette.border }]}>
    <Pressable accessibilityRole="button" accessibilityLabel={toggleLabel}
      accessibilityState={{ expanded: open }} onPress={() => setOpen(value => !value)}
      style={styles.sectionHeader}>
      <View style={styles.sectionHeaderInner}>
        <Text style={[styles.sectionTitle, { color: palette.text }]}>
          {section.label} ({section.count})
        </Text>
        <Text aria-hidden style={[styles.chevron, { color: palette.textMuted }]}>
          {open ? '▾' : '▸'}
        </Text>
      </View>
    </Pressable>
    {open ? <View style={[styles.sectionBody, { borderTopColor: palette.border }]}>
      <View style={styles.tabs}>
        {section.statuses.map(group => <Button key={group.value} size="sm"
          tone={status === group.value ? 'primary' : 'surface'}
          label={`${group.label} (${group.entries.length})`}
          onPress={() => setStatus(group.value)} palette={palette} />)}
      </View>
      {active?.entries.length ? <View style={styles.grid}
        onLayout={event => {
          const width = Math.round(event.nativeEvent.layout.width);
          setGridWidth(current => current === width ? current : width);
        }}>
        {active.entries.map(entry => <Pressable key={entry.id} accessibilityRole="button"
          accessibilityLabel={entry.title} onPress={() => onOpen(entry)}
          style={[styles.gridItem, { width: itemWidth }]}>
          <View style={[styles.card, { backgroundColor: palette.surfaceStrong, borderColor: palette.border }]}>
            <View style={styles.poster}>
              {entry.image ? <Image accessible={false} source={{ uri: entry.image }} style={styles.posterImage} />
                : <View style={[styles.posterPlaceholder, { backgroundColor: palette.surfaceMuted }]} />}
            </View>
            <Text numberOfLines={1} ellipsizeMode="tail" style={[styles.cardTitle, { color: palette.text }]}>{entry.title}</Text>
          </View>
        </Pressable>)}
      </View> : <Text style={[styles.empty, { color: palette.textMuted }]}>{active?.emptyLabel || ''}</Text>}
    </View> : null}
  </View>;
}

function EntryDialog({ entry, palette, labels, linkProps, onClose }) {
  const popup = entry;
  return <Dialog open={Boolean(popup)} title={popup?.title || ''} closeLabel={labels.close}
    onClose={onClose}
    palette={{
      ...palette,
      surfaceBorder: palette.border,
      surfaceHover: palette.surfaceMuted,
      link: palette.textMuted,
    }}
    actions={popup?.href ? <Pressable accessibilityRole="link" accessibilityLabel={labels.openEntry}
      {...(linkProps ? linkProps(popup) : {})}
      style={[styles.openLink, { backgroundColor: palette.accentStrong }]}>
      <Text style={styles.openLinkText}>{labels.openEntry}</Text>
    </Pressable> : null}>
    {popup ? <View style={styles.popupBody}>
      <Text style={[styles.popupKind, { color: palette.textMuted }]}>{popup.mediaType}</Text>
      <View style={styles.popupRow}>
        <View style={[styles.popupPoster, { backgroundColor: palette.surfaceStrong }]}>
          {popup.image ? <Image accessible={false} source={{ uri: popup.image }} style={styles.popupPosterImage} />
            : <View style={[styles.posterPlaceholder, { backgroundColor: palette.surfaceMuted }]} />}
        </View>
        <View style={styles.popupInfo}>
          <Text style={[styles.fieldLabel, { color: palette.textMuted }]}>{labels.rating}</Text>
          <Text style={[styles.rating, { color: popup.score ? '#fde047' : palette.textMuted }]}>
            {popup.score ? `★ ${popup.score}` : labels.noRating}
          </Text>
          <Text style={[styles.fieldLabel, styles.reviewLabel, { color: palette.textMuted }]}>{labels.review}</Text>
          {popup.spoiler || popup.review ? <View style={[styles.quote, {
            backgroundColor: palette.surfaceStrong,
            borderColor: palette.border,
          }]}>
            <Text aria-hidden style={[styles.quoteMark, { color: palette.link }]}>“</Text>
            <Text style={[styles.quoteText, { color: palette.textSecondary }]}>
              {popup.spoiler ? labels.spoiler : popup.review}
            </Text>
          </View> : <Text style={[styles.reviewText, { color: palette.textMuted, fontStyle: 'italic' }]}>
            {labels.noReview}
          </Text>}
        </View>
      </View>
    </View> : null}
  </Dialog>;
}

export function ProfileLibrary({ sections = [], labels: labelOverrides = {}, palette: paletteOverrides = {}, linkProps }) {
  const labels = { ...DEFAULT_LABELS, ...labelOverrides };
  const palette = { ...DEFAULT_PALETTE, ...paletteOverrides };
  const [popup, setPopup] = useState(null);
  const closePopup = () => setPopup(null);

  return <View>
    <View style={styles.sections}>
      {sections.map(section => <LibrarySection key={section.mediaType}
        section={section} palette={palette} labels={labels}
        onOpen={setPopup} />)}
    </View>
    <EntryDialog entry={popup} palette={palette} labels={labels}
      linkProps={linkProps} onClose={closePopup} />
  </View>;
}

function FavouriteSection({ section, palette, labels, onOpen }) {
  const [gridWidth, setGridWidth] = useState(0);
  const columns = gridWidth >= 900 ? 4 : gridWidth >= 600 ? 3 : 2;
  const itemWidth = gridWidth ? Math.floor((gridWidth - 16 * (columns - 1)) / columns) : 260;
  return <View style={styles.favSection}>
    <Text style={[styles.favSectionTitle, { color: palette.textMuted }]}>{section.label}</Text>
    <View style={styles.favGrid}
      onLayout={event => {
        const width = Math.round(event.nativeEvent.layout.width);
        setGridWidth(current => current === width ? current : width);
      }}>
      {section.entries.map(entry => <Pressable key={entry.id} accessibilityRole="button"
        accessibilityLabel={`${labels.review}: ${entry.title}`} onPress={() => onOpen(entry)}
        style={[styles.favItem, { width: itemWidth }]}>
        <View style={[styles.favCard, { backgroundColor: palette.surface, borderColor: palette.border }]}>
          <View style={[styles.poster, { backgroundColor: palette.surfaceStrong }]}>
            {entry.image ? <Image accessible={false} source={{ uri: entry.image }} style={styles.posterImage} />
              : <View style={[styles.posterPlaceholder, { backgroundColor: palette.surfaceMuted }]} />}
          </View>
          <View style={styles.favBody}>
            <Text numberOfLines={1} ellipsizeMode="tail" style={[styles.favTitle, { color: palette.text }]}>{entry.title}</Text>
            {(entry.statusLabel || entry.score) ? <Text numberOfLines={1} style={[styles.favMeta, { color: palette.textMuted }]}>
              {[entry.statusLabel, entry.score ? `★ ${entry.score}` : ''].filter(Boolean).join(' · ')}
            </Text> : null}
          </View>
        </View>
      </Pressable>)}
    </View>
  </View>;
}

export function ProfileFavourites({ sections = [], labels: labelOverrides = {}, palette: paletteOverrides = {}, linkProps }) {
  const labels = { ...DEFAULT_LABELS, ...labelOverrides };
  const palette = { ...DEFAULT_PALETTE, ...paletteOverrides };
  const [popup, setPopup] = useState(null);
  const closePopup = () => setPopup(null);

  return <View>
    <View style={styles.favSections}>
      {sections.map(section => <FavouriteSection key={section.mediaType}
        section={section} palette={palette} labels={labels} onOpen={setPopup} />)}
    </View>
    <EntryDialog entry={popup} palette={palette} labels={labels}
      linkProps={linkProps} onClose={closePopup} />
  </View>;
}

const styles = StyleSheet.create({
  sections: { gap: 12 },
  section: { borderWidth: 1, borderRadius: 12, overflow: 'hidden' },
  sectionHeader: { width: '100%' },
  sectionHeaderInner: {
    paddingHorizontal: 16,
    paddingVertical: 14,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
  },
  sectionTitle: { fontSize: 14, fontWeight: '600' },
  chevron: { fontSize: 16 },
  sectionBody: { borderTopWidth: 1, padding: 16 },
  tabs: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 16 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
  gridItem: { minWidth: 0 },
  card: { width: '100%', borderWidth: 1, borderRadius: 10, overflow: 'hidden' },
  poster: { width: '100%', aspectRatio: 2 / 3, overflow: 'hidden' },
  posterImage: { width: '100%', height: '100%' },
  posterPlaceholder: { width: '100%', height: '100%' },
  cardTitle: {
    paddingHorizontal: 8,
    paddingVertical: 8,
    height: 34,
    fontSize: 13,
    lineHeight: 17,
    fontWeight: '600',
  },
  empty: { paddingVertical: 16, textAlign: 'center', fontSize: 12 },
  favSections: { gap: 24 },
  favSection: { gap: 8 },
  favSectionTitle: { fontSize: 12, fontWeight: '600', textTransform: 'uppercase', letterSpacing: 0.6 },
  favGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 16 },
  favItem: { minWidth: 0 },
  favCard: { width: '100%', borderWidth: 1, borderRadius: 12, overflow: 'hidden' },
  favBody: { paddingHorizontal: 12, paddingVertical: 10, gap: 4 },
  favTitle: { fontSize: 14, fontWeight: '600' },
  favMeta: { fontSize: 12 },
  popupBody: { gap: 12 },
  popupKind: { fontSize: 11, textTransform: 'uppercase', letterSpacing: 0.6 },
  popupRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 16 },
  popupPoster: { width: 128, height: 192, borderRadius: 10, overflow: 'hidden' },
  popupPosterImage: { width: '100%', height: '100%' },
  popupInfo: { flex: 1, minWidth: 200 },
  fieldLabel: { fontSize: 11, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.6 },
  rating: { marginTop: 4, fontSize: 17, fontWeight: '700' },
  reviewLabel: { marginTop: 16 },
  reviewText: { marginTop: 4, fontSize: 14, lineHeight: 21 },
  quote: {
    position: 'relative',
    marginTop: 6,
    borderWidth: 1,
    borderRadius: 8,
    paddingLeft: 36,
    paddingRight: 14,
    paddingTop: 12,
    paddingBottom: 12,
  },
  quoteMark: {
    position: 'absolute',
    left: 10,
    top: 2,
    fontFamily: 'Georgia',
    fontSize: 34,
    lineHeight: 38,
  },
  quoteText: { fontSize: 14, lineHeight: 21, fontStyle: 'italic' },
  openLink: { paddingHorizontal: 16, paddingVertical: 9, borderRadius: 8 },
  openLinkText: { color: '#ffffff', fontSize: 14, fontWeight: '600' },
});
