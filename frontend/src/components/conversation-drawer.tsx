// Jarvis's saved conversations (Stage 2.5): a panel from the left, like a chatbot's history. Open one to see it again,
// rename it, delete it, or clear them all. Opening one only SHOWS it: Jarvis starts a new short memory, and nothing in it
// is done again. Everyone with the server's token shares this history: there are no user accounts.
import { useCallback, useEffect, useState } from 'react';
import { Modal, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { ApiError, type Api } from '@/lib/api';
import { lastUsed } from '@/lib/format';
import type { ConversationList, SavedConversation } from '@/lib/types';
import { colors, radius, space } from '@/theme';

interface Props {
  api: Api;
  current: string;
  onClose: () => void;
  onOpen: (conversation: SavedConversation) => void;
  onNew: () => void;
}

export function ConversationDrawer({ api, current, onClose, onOpen, onNew }: Props) {
  const insets = useSafeAreaInsets();
  const [list, setList] = useState<ConversationList | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [title, setTitle] = useState('');
  const [clearing, setClearing] = useState(false);

  const load = useCallback(() => {
    setProblem(null);
    api.history().then(setList, (e) => setProblem(e instanceof ApiError ? e.message : 'Could not load the conversations.'));
  }, [api]);
  useEffect(load, [load]);

  const act = async (work: () => Promise<unknown>) => {
    try {
      await work();
      load();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : 'Something went wrong.');
    }
  };
  const open = async (id: string) => {
    try {
      onOpen(await api.conversation(id));
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : 'Could not open the conversation.');
    }
  };

  return (
    <Modal transparent animationType="fade" onRequestClose={onClose} visible>
      <View style={styles.backdrop}>
        <View style={[styles.panel, { paddingTop: insets.top + space.md, paddingBottom: insets.bottom + space.md }]} accessibilityViewIsModal>
          <View style={styles.headRow}>
            <Text style={styles.title} accessibilityRole="header">
              Conversations
            </Text>
            <Pressable onPress={onClose} accessibilityRole="button" accessibilityLabel="Close conversations" style={styles.close}>
              <Text style={{ color: colors.accent, fontWeight: '600' }}>Close</Text>
            </Pressable>
          </View>
          <Pressable onPress={onNew} accessibilityRole="button" accessibilityLabel="Start a new conversation" style={styles.newButton}>
            <Text style={{ color: colors.accentText, fontWeight: '700' }}>+ New conversation</Text>
          </Pressable>
          {problem ? <Text style={styles.problem}>{problem}</Text> : null}
          {list && !list.enabled ? <Text style={styles.muted}>Saving conversations is off. Turn it on in Settings.</Text> : null}
          {list && list.enabled && list.conversations.length === 0 ? <Text style={styles.muted}>No saved conversations yet.</Text> : null}
          <ScrollView style={{ flex: 1 }} contentContainerStyle={{ gap: space.sm, paddingVertical: space.sm }}>
            {list?.conversations.map((c) => (
              <View key={c.id} style={[styles.item, c.id === current && styles.itemCurrent]}>
                {renaming === c.id ? (
                  <View style={{ gap: space.sm }}>
                    <TextInput
                      value={title}
                      onChangeText={setTitle}
                      maxLength={80}
                      autoFocus
                      style={styles.input}
                      accessibilityLabel="New name for the conversation"
                      onSubmitEditing={() => title.trim() && act(() => api.renameConversation(c.id, title.trim())).then(() => setRenaming(null))}
                    />
                    <View style={styles.row}>
                      <SmallButton label="Save" onPress={() => title.trim() && act(() => api.renameConversation(c.id, title.trim())).then(() => setRenaming(null))} />
                      <SmallButton label="Cancel" onPress={() => setRenaming(null)} />
                    </View>
                  </View>
                ) : (
                  <>
                    <Pressable onPress={() => open(c.id)} accessibilityRole="button" accessibilityLabel={`Open: ${c.title}`} style={{ minHeight: 48, justifyContent: 'center' }}>
                      <Text style={styles.itemTitle} numberOfLines={2}>
                        {c.title}
                      </Text>
                      <Text style={styles.muted}>
                        {lastUsed(c.updated)} · {Math.ceil(c.messages / 2)} {c.messages === 2 ? 'question' : 'questions'}
                      </Text>
                    </Pressable>
                    <View style={styles.row}>
                      <SmallButton
                        label="Rename"
                        hint={`Rename ${c.title}`}
                        onPress={() => {
                          setTitle(c.title);
                          setRenaming(c.id);
                        }}
                      />
                      <SmallButton label="Delete" hint={`Delete ${c.title}`} danger onPress={() => act(() => api.deleteConversation(c.id))} />
                    </View>
                  </>
                )}
              </View>
            ))}
          </ScrollView>
          {list && list.conversations.length > 0 ? (
            <Pressable
              onPress={() => (clearing ? act(() => api.clearHistory()).then(() => setClearing(false)) : setClearing(true))}
              accessibilityRole="button"
              accessibilityLabel={clearing ? 'Press again to delete every saved conversation' : 'Clear all conversations'}
              style={styles.clear}>
              <Text style={{ color: colors.danger, fontWeight: '600' }}>{clearing ? 'Press again to delete them all' : 'Clear all conversations'}</Text>
            </Pressable>
          ) : null}
          {list ? (
            <Text style={styles.muted}>
              Kept for {list.retention_days} days after the last message. Text only, never recordings. Shared by everyone who uses this server.
            </Text>
          ) : null}
        </View>
        <Pressable style={{ flex: 1 }} onPress={onClose} accessibilityLabel="Close conversations" />
      </View>
    </Modal>
  );
}

function SmallButton({ label, hint, onPress, danger }: { label: string; hint?: string; onPress: () => void; danger?: boolean }) {
  return (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityLabel={hint ?? label} style={styles.small}>
      <Text style={{ color: danger ? colors.danger : colors.accent, fontSize: 14, fontWeight: '600' }}>{label}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, flexDirection: 'row', backgroundColor: 'rgba(0,0,0,0.55)' },
  panel: { width: '86%', maxWidth: 380, backgroundColor: colors.bg, paddingHorizontal: space.lg, gap: space.sm, borderRightWidth: 1, borderRightColor: colors.border },
  headRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  title: { color: colors.text, fontSize: 22, fontWeight: '700' },
  close: { minHeight: 48, minWidth: 48, justifyContent: 'center', alignItems: 'flex-end' },
  newButton: { minHeight: 48, borderRadius: radius.md, backgroundColor: colors.accent, justifyContent: 'center', alignItems: 'center' },
  item: { padding: space.md, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border, backgroundColor: colors.card, gap: 4 },
  itemCurrent: { borderColor: colors.accent },
  itemTitle: { color: colors.text, fontSize: 15, fontWeight: '600' },
  muted: { color: colors.muted, fontSize: 13 },
  problem: { color: colors.danger, fontSize: 14 },
  row: { flexDirection: 'row', gap: space.md },
  small: { minHeight: 48, minWidth: 64, justifyContent: 'center' },
  input: { minHeight: 48, backgroundColor: colors.cardAlt, color: colors.text, borderRadius: radius.md, paddingHorizontal: 12, paddingVertical: 10, fontSize: 15, borderWidth: 1, borderColor: colors.border },
  clear: { minHeight: 48, justifyContent: 'center', alignItems: 'center' },
});
