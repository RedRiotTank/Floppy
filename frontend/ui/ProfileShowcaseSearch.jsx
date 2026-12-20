import React, { useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { Button } from './Button';
import { TextField } from './TextField';

export function ProfileShowcaseSearch({
  label = 'Search showcase',
  placeholder = 'Search showcase...',
  clearLabel = 'Clear search',
  onChangeText,
  palette = {},
}) {
  const [query, setQuery] = useState('');
  const update = value => {
    setQuery(value);
    onChangeText?.(value);
  };
  return <View style={styles.row}>
    <View style={styles.field}>
      <TextField labelHidden label={label} placeholder={placeholder} type="search"
        value={query} onChangeText={update} palette={palette} />
    </View>
    {query ? <Button tone="surface" size="sm" label={clearLabel}
      onPress={() => update('')} palette={palette} /> : null}
  </View>;
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'flex-end', gap: 8, marginBottom: 16 },
  field: { flex: 1, minWidth: 0 },
});
