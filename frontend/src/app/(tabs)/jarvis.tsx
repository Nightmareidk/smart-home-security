import { useFocusEffect, useRouter } from 'expo-router';
import { useCallback, useEffect, useRef, useState, type ComponentRef } from 'react';
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { StatusPill } from '@/components/status-pill';
import { Muted } from '@/components/ui';
import { ApiError } from '@/lib/api';
import {
  asksAgain,
  isQuestionBack,
  modelLine,
  modeLine,
  NEW_CONVERSATION,
  nextConversation,
  suggestionsOf,
  supportsMemory,
  understoodNote,
} from '@/lib/assistant';
import { useConnection } from '@/lib/connection';
import type { JarvisReply, JarvisStatus } from '@/lib/types';
import { MAX_RECORDING_SECONDS, usePushToTalk } from '@/lib/voice';
import { colors, radius, space } from '@/theme';

interface Message {
  from: 'me' | 'jarvis';
  text: string;
  failed?: boolean;
  /** Only when a language model chose which part of the house to read. Kept with the message, so it does not change
   * when the mode changes later. */
  note?: string | null;
  /** With a question back: whole questions to ask instead. Choosing one only fills the message box. */
  suggestions?: string[];
}

const TONES = { good: colors.accent, muted: colors.muted, warning: colors.warning };

const EXAMPLES = ['Turn on the light', 'Is there a mold risk?', 'Who is home?', 'Water the plants', 'Lock the door', 'Is everything okay?'];
const GREETING: Message = { from: 'jarvis', text: "Hi, I'm Jarvis. Type a command or a question. Say help to hear what I can do. I never unlock the door." };

export default function Jarvis() {
  const { api, status } = useConnection();
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const [messages, setMessages] = useState<Message[]>([GREETING]);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [model, setModel] = useState<JarvisStatus | null>(null);
  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  // Stage 2.3.7: this screen's conversation with the server, so "and yesterday?" follows the last question. Only the id
  // is kept here; the server remembers what the last question was about, for 15 minutes. Another server: a new one.
  const conversation = useRef(NEW_CONVERSATION);
  useEffect(() => {
    conversation.current = NEW_CONVERSATION;
  }, [api]);
  const input = useRef<ComponentRef<typeof TextInput>>(null);

  // An older server has no status: then nothing is shown, and Jarvis works as before. Read again whenever this tab is
  // shown, so a mode changed in Settings (here or in another app) is shown.
  const refreshModel = useCallback(() => {
    api?.jarvisStatus().then(setModel, () => setModel(null));
  }, [api]);
  useFocusEffect(refreshModel);
  const mode = modeLine(model);
  const state = modelLine(model);
  const memory = supportsMemory(model);

  const newConversation = () => {
    conversation.current = NEW_CONVERSATION;
    setMessages([GREETING]);
    setText('');
  };

  const add = (m: Message) => {
    setMessages((old) => [...old, m]);
    setTimeout(() => scroll.current?.scrollToEnd({ animated: true }), 50);
  };

  const show = (res: JarvisReply) =>
    // A question back is not a failure: JARVIS did not guess. Its suggestions are only offered, never sent.
    add({ from: 'jarvis', text: res.reply, failed: !res.ok && !isQuestionBack(res) && !asksAgain(res), note: understoodNote(res), suggestions: suggestionsOf(res) });

  // Stage 2.4: push to talk. Press to start, press again to send (or it sends by itself after 15 seconds). The laptop
  // hears it (Whisper), JARVIS answers exactly as for typed text, and the reply is spoken here.
  const voice = usePushToTalk(api);
  const stopTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const talk = async () => {
    if (busy || !api) return;
    if (!voice.recording) {
      const problem = await voice.start().catch(() => 'The microphone could not be started.');
      if (problem) add({ from: 'jarvis', text: problem, failed: true });
      else stopTimer.current = setTimeout(() => void finishTalk(), MAX_RECORDING_SECONDS * 1000);
      return;
    }
    await finishTalk();
  };
  const finishTalk = async () => {
    if (stopTimer.current) clearTimeout(stopTimer.current);
    stopTimer.current = null;
    setBusy(true);
    try {
      const res = await voice.finish(supportsMemory(model) ? conversation.current : undefined);
      if (!res) return;
      add({ from: 'me', text: res.heard ? `🎤 ${res.heard}` : '🎤 (nothing heard)' });
      conversation.current = nextConversation(conversation.current, res);
      show(res);
      await voice.play(res.audio).catch(() => undefined); // the words are shown even if the sound cannot be played
    } catch (e) {
      add({ from: 'jarvis', text: e instanceof ApiError ? e.message : 'Something went wrong.', failed: true });
    } finally {
      setBusy(false);
      refreshModel();
    }
  };

  const send = async (raw: string) => {
    const t = raw.trim();
    if (!t || busy || !api) return;
    setText('');
    add({ from: 'me', text: t });
    setBusy(true);
    try {
      // An older server has no memory and refuses the field: then every question is on its own, as before.
      const status = model ?? (await api.jarvisStatus().catch(() => null));
      const res = await api.jarvis(t, supportsMemory(status) ? conversation.current : undefined);
      conversation.current = nextConversation(conversation.current, res);
      show(res);
    } catch (e) {
      add({ from: 'jarvis', text: e instanceof ApiError ? e.message : 'Something went wrong.', failed: true });
    } finally {
      setBusy(false);
      refreshModel();
    }
  };

  return (
    <KeyboardAvoidingView style={{ flex: 1, backgroundColor: colors.bg }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <View style={{ paddingTop: insets.top + space.lg, paddingHorizontal: space.lg, gap: 8 }}>
        <View style={styles.titleRow}>
          <Text style={styles.title} accessibilityRole="header">
            Jarvis
          </Text>
          {memory ? (
            <Pressable
              onPress={newConversation}
              disabled={busy}
              accessibilityRole="button"
              accessibilityLabel="New conversation"
              accessibilityHint="Clears the messages. Jarvis forgets what you asked before."
              style={[styles.newChat, { opacity: busy ? 0.4 : 1 }]}>
              <Text style={{ color: colors.accent, fontSize: 13, fontWeight: '600' }}>New conversation</Text>
            </Pressable>
          ) : null}
        </View>
        <StatusPill status={status} />
        {mode ? (
          <Pressable
            onPress={() => router.push('/settings')}
            accessibilityRole="button"
            accessibilityLabel={`Jarvis intelligence. ${mode.text}. Change in Settings`}
            style={styles.mode}>
            <Text style={{ color: colors.text, fontSize: 13, fontWeight: '600', flexShrink: 1 }}>{mode.text}</Text>
            <Text style={{ color: colors.accent, fontSize: 13, fontWeight: '600' }}>Change</Text>
          </Pressable>
        ) : null}
        {state ? (
          <Text style={{ color: TONES[state.tone], fontSize: 13 }} accessibilityLabel={`Jarvis: ${state.text}`}>
            {state.text}
          </Text>
        ) : null}
      </View>
      <ScrollView ref={scroll} style={{ flex: 1 }} contentContainerStyle={{ padding: space.lg, gap: space.sm }} keyboardShouldPersistTaps="handled">
        {messages.map((m, i) => (
          <View key={i} style={[styles.bubble, m.from === 'me' ? styles.mine : styles.theirs, m.failed && styles.failed]}>
            <Text style={{ color: m.from === 'me' ? colors.accentText : colors.text, fontSize: 16 }}>{m.text}</Text>
            {m.note ? <Text style={styles.note}>{m.note}</Text> : null}
            {m.suggestions?.length ? (
              <View style={styles.suggestions}>
                {m.suggestions.map((s) => (
                  <Pressable
                    key={s}
                    onPress={() => {
                      setText(s);
                      input.current?.focus();
                    }}
                    accessibilityRole="button"
                    accessibilityLabel={`Put in the message box: ${s}`}
                    accessibilityHint="Does not send it. Press Send to ask."
                    style={styles.suggestion}>
                    <Text style={{ color: colors.accent, fontSize: 14, fontWeight: '600' }}>{s}</Text>
                  </Pressable>
                ))}
              </View>
            ) : null}
          </View>
        ))}
        {voice.recording ? <Muted>Listening… press Stop when you are done.</Muted> : busy ? <Muted>Jarvis is thinking…</Muted> : null}
      </ScrollView>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ flexGrow: 0 }} contentContainerStyle={{ paddingHorizontal: space.lg, gap: 8, paddingBottom: 8 }} keyboardShouldPersistTaps="handled">
        {EXAMPLES.map((e) => (
          <Pressable key={e} onPress={() => send(e)} accessibilityRole="button" accessibilityLabel={e} style={styles.chip}>
            <Text style={{ color: colors.text, fontSize: 13 }}>{e}</Text>
          </Pressable>
        ))}
      </ScrollView>
      <View style={[styles.inputRow, { paddingBottom: Math.max(insets.bottom, space.md) }]}>
        <TextInput
          ref={input}
          style={styles.input}
          value={text}
          onChangeText={setText}
          onSubmitEditing={() => send(text)}
          placeholder="Ask Jarvis…"
          placeholderTextColor={colors.muted}
          returnKeyType="send"
          maxLength={200}
          accessibilityLabel="Message to Jarvis"
        />
        {memory ? (
          <Pressable
            onPress={() => void talk()}
            disabled={busy && !voice.recording}
            accessibilityRole="button"
            accessibilityLabel={voice.recording ? 'Stop and send what you said' : 'Speak to Jarvis'}
            accessibilityHint={voice.recording ? undefined : `Records up to ${MAX_RECORDING_SECONDS} seconds. Press again to send.`}
            style={[styles.talk, voice.recording && styles.talking, { opacity: busy && !voice.recording ? 0.4 : 1 }]}>
            <Text style={{ color: voice.recording ? colors.accentText : colors.accent, fontWeight: '700' }}>{voice.recording ? 'Stop' : 'Talk'}</Text>
          </Pressable>
        ) : null}
        <Pressable
          onPress={() => send(text)}
          disabled={busy || !text.trim() || voice.recording}
          accessibilityRole="button"
          accessibilityLabel="Send"
          style={[styles.send, { opacity: busy || !text.trim() ? 0.4 : 1 }]}>
          <Text style={{ color: colors.accentText, fontWeight: '700' }}>Send</Text>
        </Pressable>
      </View>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  title: { color: colors.text, fontSize: 28, fontWeight: '700', letterSpacing: -0.5 },
  titleRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space.sm },
  talk: { minWidth: 56, minHeight: 48, borderRadius: radius.md, paddingHorizontal: 12, justifyContent: 'center', alignItems: 'center', borderWidth: 1, borderColor: colors.accent },
  talking: { backgroundColor: colors.warning, borderColor: colors.warning },
  newChat: { minHeight: 48, justifyContent: 'center', paddingHorizontal: 12, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border },
  mode: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space.sm, minHeight: 48, paddingHorizontal: 12, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border, backgroundColor: colors.card },
  bubble: { maxWidth: '85%', borderRadius: radius.lg, paddingHorizontal: 14, paddingVertical: 10 },
  mine: { alignSelf: 'flex-end', backgroundColor: colors.accent },
  theirs: { alignSelf: 'flex-start', backgroundColor: colors.card, borderWidth: 1, borderColor: colors.border },
  failed: { borderColor: colors.warning },
  note: { color: colors.muted, fontSize: 12, marginTop: 6 },
  suggestions: { gap: 6, marginTop: 8 },
  suggestion: { minHeight: 48, justifyContent: 'center', paddingHorizontal: 12, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border, backgroundColor: colors.cardAlt },
  chip: { borderRadius: radius.pill, borderWidth: 1, borderColor: colors.border, backgroundColor: colors.card, paddingHorizontal: 12, paddingVertical: 8 },
  inputRow: { flexDirection: 'row', gap: 8, paddingHorizontal: space.lg, paddingTop: 8, borderTopWidth: 1, borderTopColor: colors.border, backgroundColor: colors.card },
  input: { flex: 1, minWidth: 0, backgroundColor: colors.cardAlt, color: colors.text, borderRadius: radius.md, paddingHorizontal: 14, paddingVertical: 12, fontSize: 16, borderWidth: 1, borderColor: colors.border },
  send: { backgroundColor: colors.accent, borderRadius: radius.md, paddingHorizontal: 16, justifyContent: 'center' },
});
