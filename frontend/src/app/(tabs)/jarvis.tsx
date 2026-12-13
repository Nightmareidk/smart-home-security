import { Ionicons } from '@expo/vector-icons';
import { useFocusEffect } from 'expo-router';
import { useCallback, useEffect, useRef, useState, type ComponentRef } from 'react';
import { Keyboard, KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { ConversationDrawer } from '@/components/conversation-drawer';
import { StatusPill } from '@/components/status-pill';
import { ApiError } from '@/lib/api';
import {
  aiDots,
  asksAgain,
  DOT_WORDS,
  isQuestionBack,
  NEW_CONVERSATION,
  nextConversation,
  suggestionsOf,
  supportsMemory,
  understoodNote,
  type Dot,
} from '@/lib/assistant';
import { useConnection } from '@/lib/connection';
import { lastUsed } from '@/lib/format';
import type { JarvisReply, JarvisStatus, SavedConversation } from '@/lib/types';
import { MAX_RECORDING_SECONDS, usePushToTalk } from '@/lib/voice';
import { colors, radius, space } from '@/theme';

interface Message {
  from: 'me' | 'jarvis' | 'info';
  text: string;
  failed?: boolean;
  /** Only when a language model chose which part of the house to read. Kept with the message, so it does not change
   * when the mode changes later. */
  note?: string | null;
  /** With a question back: whole questions to ask instead. Choosing one only fills the message box. */
  suggestions?: string[];
  spoken?: boolean;
}

const EXAMPLES = ['Turn on the light', 'Is there a mold risk?', 'Who is home?', 'Water the plants', 'Lock the door', 'Is everything okay?'];
const GREETING: Message = { from: 'jarvis', text: "Hi, I'm Jarvis. Type a command or a question. Say help to hear what I can do. I never unlock the door." };
const DOT_COLORS: Record<Dot, string> = { ok: colors.accent, down: colors.danger, off: colors.border, unknown: colors.muted };

export default function Jarvis() {
  const { api, status } = useConnection();
  const insets = useSafeAreaInsets();
  const [messages, setMessages] = useState<Message[]>([GREETING]);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [model, setModel] = useState<JarvisStatus | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [seconds, setSeconds] = useState(0);
  // Android (fix after phone testing): Expo Go draws edge to edge, so the window is not made smaller for the keyboard.
  // The screen moves its own input row up instead (KeyboardAvoidingView below), and shows the newest message.
  useEffect(() => {
    const shown = Keyboard.addListener('keyboardDidShow', () => setTimeout(() => scroll.current?.scrollToEnd({ animated: true }), 50));
    return () => shown.remove();
  }, []);
  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  const input = useRef<ComponentRef<typeof TextInput>>(null);
  // Stage 2.3.7: this screen's short memory on the server (forgotten after 15 minutes). Stage 2.5: the saved conversation
  // the messages are added to ("new" until the server makes one). Another server: both start again.
  const conversation = useRef(NEW_CONVERSATION);
  const history = useRef(NEW_CONVERSATION);
  useEffect(() => {
    conversation.current = NEW_CONVERSATION;
    history.current = NEW_CONVERSATION;
  }, [api]);

  // An older server has no status: then nothing is shown, and Jarvis works as before. Read again whenever this tab is
  // shown, so a change in Settings is shown.
  const refreshModel = useCallback(() => {
    api?.jarvisStatus().then(setModel, () => setModel(null));
  }, [api]);
  useFocusEffect(refreshModel);
  const memory = supportsMemory(model);
  const dots = aiDots(model);

  const add = (m: Message) => setMessages((old) => [...old, m]);
  const show = (res: JarvisReply) =>
    // A question back is not a failure: JARVIS did not guess. Its suggestions are only offered, never sent.
    add({ from: 'jarvis', text: res.reply, failed: !res.ok && !isQuestionBack(res) && !asksAgain(res), note: understoodNote(res), suggestions: suggestionsOf(res) });
  const remember = (res: JarvisReply) => {
    conversation.current = nextConversation(conversation.current, res);
    if (typeof res.history_id === 'string' && /^[A-Za-z0-9_-]{22}$/.test(res.history_id)) history.current = res.history_id;
  };

  const newConversation = () => {
    conversation.current = NEW_CONVERSATION;
    history.current = NEW_CONVERSATION;
    setMessages([GREETING]);
    setText('');
    setDrawer(false);
  };

  /** A saved conversation, shown as it was. JARVIS starts a NEW short memory: nothing in it is done or confirmed again. */
  const reopen = (saved: SavedConversation) => {
    conversation.current = NEW_CONVERSATION;
    history.current = saved.id;
    const when = lastUsed(saved.updated); // the phone's own time (toLocaleString gave UTC on Android)
    setMessages([
      { from: 'info', text: `Earlier conversation, last used ${when}. It is shown as it was: readings may have changed since, and nothing in it is done again.` },
      ...saved.messages.map((m): Message => ({ from: m.role === 'user' ? 'me' : 'jarvis', text: m.text, spoken: m.spoken })),
    ]);
    setDrawer(false);
  };

  // Stage 2.4: push to talk. Press to start, press again to send (or it sends by itself after 15 seconds). The laptop
  // hears it (Whisper), JARVIS answers exactly as for typed text, and the reply is spoken here.
  const voice = usePushToTalk(api);
  const stopTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    if (!voice.recording) return;
    setSeconds(0);
    const tick = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(tick);
  }, [voice.recording]);
  const talk = async () => {
    if (busy || !api) return;
    if (!voice.recording) {
      voice.stopSpeaking();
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
      const res = await voice.finish(memory ? conversation.current : undefined, memory ? history.current : undefined);
      if (!res) return;
      add({ from: 'me', text: res.heard ? res.heard : '(nothing heard)', spoken: true });
      remember(res);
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
      // An older server has no memory and refuses the fields: then every question is on its own, as before.
      const status = model ?? (await api.jarvisStatus().catch(() => null));
      const withMemory = supportsMemory(status);
      const res = await api.jarvis(t, withMemory ? conversation.current : undefined, withMemory ? history.current : undefined);
      remember(res);
      show(res);
    } catch (e) {
      add({ from: 'jarvis', text: e instanceof ApiError ? e.message : 'Something went wrong.', failed: true });
    } finally {
      setBusy(false);
      refreshModel();
    }
  };

  const activity = voice.recording
    ? `Recording ${seconds}s (up to ${MAX_RECORDING_SECONDS}s): press Stop to send`
    : busy
      ? 'Jarvis is thinking…'
      : voice.speaking
        ? 'Speaking…'
        : null;

  return (
    <KeyboardAvoidingView style={{ flex: 1, backgroundColor: colors.bg }} behavior={Platform.OS === 'web' ? undefined : 'padding'}>
      <View style={[styles.header, { paddingTop: insets.top + space.md }]}>
        <View style={styles.titleRow}>
          <Text style={styles.title} accessibilityRole="header">
            Jarvis
          </Text>
          {memory ? (
            <View style={styles.headerButtons}>
              <Pressable onPress={() => setDrawer(true)} accessibilityRole="button" accessibilityLabel="Conversation history" style={styles.iconButton}>
                <Ionicons name="time-outline" size={22} color={colors.accent} />
              </Pressable>
              <Pressable
                onPress={newConversation}
                disabled={busy}
                accessibilityRole="button"
                accessibilityLabel="New conversation"
                accessibilityHint="Clears the messages. Jarvis forgets what you asked before."
                style={[styles.iconButton, { opacity: busy ? 0.4 : 1 }]}>
                <Ionicons name="create-outline" size={22} color={colors.accent} />
              </Pressable>
            </View>
          ) : null}
        </View>
        <View style={styles.statusRow}>
          <StatusPill status={status} />
          {model ? (
            <>
              <AiDot name="Local AI" dot={dots.local} />
              <AiDot name="Cloud AI" dot={dots.cloud} />
            </>
          ) : null}
        </View>
      </View>
      <ScrollView
        ref={scroll}
        style={{ flex: 1 }}
        contentContainerStyle={{ padding: space.lg, gap: space.sm }}
        keyboardShouldPersistTaps="handled"
        onContentSizeChange={() => scroll.current?.scrollToEnd({ animated: true })}>
        {messages.map((m, i) =>
          m.from === 'info' ? (
            <Text key={i} style={styles.info}>
              {m.text}
            </Text>
          ) : (
            <View key={i} style={[styles.bubble, m.from === 'me' ? styles.mine : styles.theirs, m.failed && styles.failed]}>
              <Text style={{ color: m.from === 'me' ? colors.accentText : colors.text, fontSize: 16 }}>
                {m.spoken ? '🎤 ' : ''}
                {m.text}
              </Text>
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
          ),
        )}
      </ScrollView>
      {activity ? (
        <View style={styles.activity} accessibilityLiveRegion="polite">
          {voice.recording ? <View style={styles.recDot} /> : null}
          <Text style={{ color: voice.recording ? colors.warning : colors.muted, fontSize: 14, flexShrink: 1 }}>{activity}</Text>
          {voice.speaking && !voice.recording && !busy ? (
            <Pressable onPress={voice.stopSpeaking} accessibilityRole="button" accessibilityLabel="Stop speaking" style={styles.smallButton}>
              <Text style={{ color: colors.accent, fontWeight: '600' }}>Stop</Text>
            </Pressable>
          ) : null}
        </View>
      ) : null}
      <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ flexGrow: 0 }} contentContainerStyle={{ paddingHorizontal: space.lg, gap: 8, paddingBottom: 8 }} keyboardShouldPersistTaps="handled">
        {EXAMPLES.map((e) => (
          <Pressable key={e} onPress={() => send(e)} accessibilityRole="button" accessibilityLabel={e} style={styles.chip}>
            <Text style={{ color: colors.text, fontSize: 13 }}>{e}</Text>
          </Pressable>
        ))}
      </ScrollView>
      {/* The tab bar below already keeps clear of the system bar, so no extra bottom gap here. */}
      <View style={[styles.inputRow, { paddingBottom: space.sm }]}>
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
            <Ionicons name={voice.recording ? 'stop' : 'mic'} size={22} color={voice.recording ? colors.accentText : colors.accent} />
          </Pressable>
        ) : null}
        <Pressable
          onPress={() => send(text)}
          disabled={busy || !text.trim() || voice.recording}
          accessibilityRole="button"
          accessibilityLabel="Send"
          style={[styles.send, { opacity: busy || !text.trim() || voice.recording ? 0.4 : 1 }]}>
          <Text style={{ color: colors.accentText, fontWeight: '700' }}>Send</Text>
        </Pressable>
      </View>
      {api && drawer ? <ConversationDrawer api={api} onClose={() => setDrawer(false)} onOpen={reopen} onNew={newConversation} current={history.current} /> : null}
    </KeyboardAvoidingView>
  );
}

function AiDot({ name, dot }: { name: string; dot: Dot }) {
  return (
    <View style={styles.dotRow} accessibilityLabel={`${name}: ${DOT_WORDS[dot]}`}>
      <View style={[styles.dot, { backgroundColor: DOT_COLORS[dot] }, dot === 'off' && styles.dotOff]} />
      <Text style={{ color: dot === 'off' ? colors.muted : colors.text, fontSize: 13 }}>{name}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  header: { paddingHorizontal: space.lg, paddingBottom: space.sm, gap: 8, borderBottomWidth: 1, borderBottomColor: colors.border },
  title: { color: colors.text, fontSize: 28, fontWeight: '700', letterSpacing: -0.5 },
  titleRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space.sm },
  headerButtons: { flexDirection: 'row', gap: 4 },
  iconButton: { width: 48, height: 48, borderRadius: radius.md, alignItems: 'center', justifyContent: 'center' },
  statusRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: space.md },
  dotRow: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  dot: { width: 10, height: 10, borderRadius: 5 },
  dotOff: { borderWidth: 1, borderColor: colors.muted },
  bubble: { maxWidth: '85%', borderRadius: radius.lg, paddingHorizontal: 14, paddingVertical: 10 },
  mine: { alignSelf: 'flex-end', backgroundColor: colors.accent },
  theirs: { alignSelf: 'flex-start', backgroundColor: colors.card, borderWidth: 1, borderColor: colors.border },
  failed: { borderColor: colors.warning },
  info: { color: colors.muted, fontSize: 13, textAlign: 'center', paddingHorizontal: space.md },
  note: { color: colors.muted, fontSize: 12, marginTop: 6 },
  suggestions: { gap: 6, marginTop: 8 },
  suggestion: { minHeight: 48, justifyContent: 'center', paddingHorizontal: 12, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border, backgroundColor: colors.cardAlt },
  activity: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: space.lg, paddingBottom: 6, minHeight: 32 },
  recDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: colors.danger },
  smallButton: { minHeight: 48, minWidth: 48, paddingHorizontal: 10, justifyContent: 'center', alignItems: 'center' },
  chip: { minHeight: 48, justifyContent: 'center', borderRadius: radius.pill, borderWidth: 1, borderColor: colors.border, backgroundColor: colors.card, paddingHorizontal: 12 },
  inputRow: { flexDirection: 'row', gap: 8, paddingHorizontal: space.lg, paddingTop: 8, borderTopWidth: 1, borderTopColor: colors.border, backgroundColor: colors.card },
  input: { flex: 1, minWidth: 0, backgroundColor: colors.cardAlt, color: colors.text, borderRadius: radius.md, paddingHorizontal: 14, paddingVertical: 12, fontSize: 16, borderWidth: 1, borderColor: colors.border },
  talk: { width: 48, minHeight: 48, borderRadius: radius.md, justifyContent: 'center', alignItems: 'center', borderWidth: 1, borderColor: colors.accent },
  talking: { backgroundColor: colors.warning, borderColor: colors.warning },
  send: { minHeight: 48, backgroundColor: colors.accent, borderRadius: radius.md, paddingHorizontal: 16, justifyContent: 'center' },
});
