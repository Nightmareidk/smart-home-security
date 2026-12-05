import { Ionicons } from '@expo/vector-icons';
import { StyleSheet, Text, View } from 'react-native';

import { Big, Button, Card, Label, Meter, Muted, Pill, SwitchRow } from '@/components/ui';
import { useConnection } from '@/lib/connection';
import { armedPill, deviceHint, doorPill, houseProblem, liveNote, readingNote, viewMold, viewReading, viewSafety, type Note, type PillView, type ReadingView } from '@/lib/freshness';
import { num } from '@/lib/format';
import { useLive } from '@/lib/use-live';
import { colors } from '@/theme';

// ---- small pieces ---------------------------------------------------------------------------------------

/** How old a reading is. Not green, even for a live reading: a working sensor does not mean that the house is safe. */
function ReadingNote({ note }: { note: Note }) {
  const color = note.tone === 'live' ? colors.muted : colors.warning;
  return (
    <View style={styles.note}>
      <Ionicons aria-hidden name={note.tone === 'live' ? 'radio-outline' : 'time-outline'} size={14} color={color} style={styles.noteIcon} />
      <Text style={[styles.noteText, { color }]}>{note.text}</Text>
    </View>
  );
}

/** One note if they all say the same, otherwise null, so that each one gets its own. */
function sharedNote(views: ReadingView[]): Note | null {
  const notes = views.map(readingNote);
  return notes.every((note) => note.text === notes[0].text) ? notes[0] : null;
}

export function StatePill({ view }: { view: PillView }) {
  return <Pill text={view.text} color={{ good: colors.accent, warning: colors.warning, muted: colors.muted }[view.tone]} />;
}

function NoData() {
  const { status } = useConnection();
  return <Muted>{status === 'live' || status === 'connecting' ? 'Waiting for the server…' : 'Connection lost. There is nothing to show yet.'}</Muted>;
}

// ---- connection --------------------------------------------------------------------------------------------

/** Says what is wrong if some information cannot be current. Shows nothing while everything is connected. */
export function ConnectionNotice() {
  const { status } = useConnection();
  const { live, link } = useLive();
  if (status === 'unconfigured' || link === 'connected' || (!live && (link === 'unknown' || status === 'connecting'))) return null;
  const shown = live ? ' This shows what was last known.' : '';
  const problem = status === 'unauthorised' ? 'The server did not accept the access token. Check it in Settings.' : 'The app cannot reach the server.';
  const [title, text] = {
    app_lost: ['Connection lost', problem + shown],
    house_lost: ['Connection lost', `${houseProblem(live)}${shown}`],
    unknown: ['Update the server', 'This server cannot say how old its information is. Update it, then restart it.'],
  }[link];
  return (
    <Card style={{ borderColor: colors.warning }}>
      <View aria-live="polite" style={{ gap: 4 }}>
        <Text style={[styles.title, { color: colors.warning }]}>{title}</Text>
        <Text style={styles.text}>{text}</Text>
      </View>
    </Card>
  );
}

// ---- fire and gas -------------------------------------------------------------------------------------------

function flameText({ value, current }: ReadingView): string {
  if (current) return value ? 'Flame detected' : 'No flame detected';
  return value ? 'Last known: flame' : 'Last known: no flame';
}

export function SafetyCard() {
  const { live, elapsed, connected } = useLive();
  if (!live) {
    return (
      <Card>
        <Label>Fire and gas</Label>
        <NoData />
      </Card>
    );
  }
  const { level, title, text, flame, gas } = viewSafety(live.fire_and_gas, elapsed, connected);
  const limit = live.fire_and_gas.gas_limit;
  const color = { danger: colors.danger, last_danger: colors.danger, unknown: colors.warning, clear: colors.border }[level];
  const shared = sharedNote([flame, gas]);
  const row = (name: string, view: ReadingView, value: string, danger: boolean | null) => (
    <View style={{ gap: 2 }}>
      <View style={styles.row}>
        <Text style={[styles.text, { flexShrink: 1 }]}>{name}</Text>
        <Text style={[styles.value, { color: danger ? colors.danger : view.current ? colors.text : colors.muted }]}>{view.value === null ? 'Unavailable' : value}</Text>
      </View>
      {shared ? null : <ReadingNote note={readingNote(view)} />}
    </View>
  );
  return (
    <Card style={{ borderColor: color, borderWidth: level === 'danger' || level === 'last_danger' ? 2 : 1 }}>
      <Label>Fire and gas</Label>
      {title ? (
        <View role={level === 'danger' || level === 'last_danger' ? 'alert' : undefined} style={{ gap: 4 }}>
          <View style={styles.heading}>
            <Ionicons aria-hidden name={level === 'unknown' ? 'help-circle-outline' : 'warning'} size={22} color={color} />
            <Text style={[styles.title, { color, flex: 1 }]}>{title}</Text>
          </View>
          <Text style={styles.text}>{text}</Text>
        </View>
      ) : null}
      {row('Flame sensor', flame, flameText(flame), live.fire_and_gas.flame.danger)}
      {row(limit === null ? 'Gas level' : `Gas level (alert at ${num(limit)})`, gas, `${gas.value === null ? '' : Math.round(gas.value * 10) / 10} / 100`, live.fire_and_gas.gas.danger)}
      {shared ? <ReadingNote note={shared} /> : null}
      {title ? null : <Muted>{text}</Muted>}
    </Card>
  );
}

// ---- climate and mold -----------------------------------------------------------------------------------------

export function ClimateCard() {
  const { live, elapsed, connected } = useLive();
  if (!live) {
    return (
      <Card>
        <Label>Bathroom climate</Label>
        <NoData />
      </Card>
    );
  }
  const found = live.environment.readings;
  const temperature = viewReading(found.temperature, elapsed, connected);
  const humidity = viewReading(found.humidity, elapsed, connected);
  const air = viewReading(found.air_quality, elapsed, connected);
  // Readings can arrive separately, so their ages can be different. They only need their own notes if one is not live.
  const allLive = liveNote(air.value === null ? [temperature, humidity] : [temperature, humidity, air]);
  const shared = allLive ?? liveNote([temperature, humidity]) ?? sharedNote([temperature, humidity]);
  const airNote = readingNote(air);
  const mold = viewMold(live.environment, elapsed, connected);
  const reading = (name: string, view: ReadingView<number>, digits: number, unit: string) => (
    <View style={styles.half}>
      <Muted>{name}</Muted>
      {view.value === null ? (
        <Text style={[styles.title, { color: colors.muted }]}>Unavailable</Text>
      ) : (
        <Big unit={unit} color={view.current ? colors.text : colors.muted}>
          {num(view.value, digits)}
        </Big>
      )}
      {shared ? null : <ReadingNote note={readingNote(view)} />}
    </View>
  );
  return (
    <Card>
      <Label>Bathroom climate</Label>
      <View style={styles.halves}>
        {reading('Temperature', temperature, 1, '°C')}
        {reading('Humidity', humidity, 0, '%')}
      </View>
      {shared ? <ReadingNote note={shared} /> : null}
      {air.value === null ? null : (
        <View style={{ gap: 2 }}>
          <Muted>Air quality {num(air.value)} / 100 (higher is better)</Muted>
          {allLive || airNote.text === shared?.text ? null : <ReadingNote note={airNote} />}
        </View>
      )}
      {mold.level === 'unknown' ? <Muted>{mold.text}</Muted> : null}
    </Card>
  );
}

export function MoldCard() {
  const { act } = useConnection();
  const { live, elapsed, connected } = useLive();
  const mold = live ? viewMold(live.environment, elapsed, connected) : null;
  if (!mold?.title) return null;
  return (
    <Card style={{ borderColor: colors.warning }}>
      <Label>{mold.title}</Label>
      <Text style={styles.text}>{mold.text}</Text>
      <Button label="Turn on the fan" tone="quiet" onPress={() => act((api) => api.setActuator('fan', 'on'))} />
    </Card>
  );
}

// ---- plants ---------------------------------------------------------------------------------------------------

export function SoilCard({ meters = false }: { meters?: boolean }) {
  const { live, elapsed, connected } = useLive();
  const plants = live?.plants.plants.map((plant) => ({ plant, view: viewReading(plant, elapsed, connected) })) ?? [];
  const shared = plants.length > 1 ? sharedNote(plants.map(({ view }) => view)) : null;
  return (
    <Card>
      <Label>Soil moisture</Label>
      {!live ? <NoData /> : null}
      {live && plants.length === 0 ? (
        <ReadingNote note={readingNote({ value: null, status: connected ? live.plants.status : 'app_offline', problem: live.plants.problem, age: null, current: false })} />
      ) : null}
      {plants.map(({ plant, view }) => {
        const dry = plant.below_dry_limit === true;
        return (
          <View key={plant.plant} style={{ gap: 6 }}>
            <View style={styles.row}>
              <Text style={styles.text}>Plant {plant.plant}</Text>
              <Text style={[styles.value, { color: !view.current ? colors.muted : dry ? colors.warning : colors.text }]}>
                {num(view.value)}%{dry ? (view.current ? ' · dry' : ' · was dry') : ''}
              </Text>
            </View>
            {meters ? <Meter value={view.value ?? 0} color={!view.current ? colors.muted : dry ? colors.warning : colors.accent} /> : null}
            {shared ? null : <ReadingNote note={readingNote(view)} />}
          </View>
        );
      })}
      {shared ? <ReadingNote note={shared} /> : null}
    </Card>
  );
}

// ---- quick controls ---------------------------------------------------------------------------------------------

const QUICK = [
  ['Light', 'light'],
  ['Fan', 'fan'],
  ['Humidifier', 'humidifier'],
] as const;

/** On and off, never toggle. A switch shows the last report, and says if that is not confirmed. */
export function QuickControls() {
  const { snapshot, act } = useConnection();
  const { live, connected } = useLive();
  return (
    <Card>
      <Label>Quick controls</Label>
      {QUICK.map(([label, name]) => (
        <SwitchRow
          key={name}
          label={label}
          hint={live ? (deviceHint(live.devices[name], connected) ?? undefined) : undefined}
          value={snapshot?.actuators[name]}
          onChange={(on) => act((api) => api.setActuator(name, on ? 'on' : 'off'))}
        />
      ))}
    </Card>
  );
}

// ---- security ---------------------------------------------------------------------------------------------------

export function SecurityCard() {
  const { snapshot } = useConnection();
  const { live, connected, link } = useLive();
  return (
    <Card>
      <Label>Security</Label>
      {live ? (
        <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap' }}>
          <StatePill view={armedPill(snapshot?.armed, link)} />
          <DoorPill />
        </View>
      ) : (
        <NoData />
      )}
      {live && connected && live.door.state !== null && live.door.status !== 'reported' ? <Muted>The door lock cannot be confirmed now.</Muted> : null}
    </Card>
  );
}

function DoorPill() {
  const { live, connected } = useLive();
  if (!live) return null;
  const { text, tone } = doorPill(live.door, connected);
  return <StatePill view={{ tone, text: `${text.startsWith('Last known') ? 'Door' : 'Door:'} ${text.toLowerCase()}` }} />;
}

export function FrontDoorPill() {
  const { live, connected } = useLive();
  return <StatePill view={live ? doorPill(live.door, connected) : { text: 'Unknown', tone: 'muted' }} />;
}

const styles = StyleSheet.create({
  note: { flexDirection: 'row', alignItems: 'flex-start', gap: 6 },
  noteIcon: { marginTop: 2 },
  noteText: { flex: 1, fontSize: 13, lineHeight: 18 },
  heading: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  title: { fontSize: 18, fontWeight: '700' },
  text: { color: colors.text, fontSize: 16 },
  row: { flexDirection: 'row', justifyContent: 'space-between', gap: 12 },
  value: { fontSize: 16, fontWeight: '600', textAlign: 'right' },
  halves: { flexDirection: 'row', flexWrap: 'wrap', gap: 16 },
  half: { flex: 1, minWidth: 120, gap: 2 },
});
