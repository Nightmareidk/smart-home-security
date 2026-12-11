#include "door_core.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace {

struct Msg { char topic[48]; char payload[120]; uint8_t retained; };
const int QN = 24;
Msg queue_[QN];
int qhead = 0, qtail = 0;

char pin_[PIN_MAX_LEN + 1];
char typed[PIN_MAX_LEN + 1];
int typed_len = 0;
uint32_t typed_at = 0;

struct User { uint16_t id; char name[24]; bool used; };
User users[MAX_USERS];

bool locked = true;
bool has_relock = false;
uint32_t relock_at = 0;
int fails = 0;
bool lockedout = false;
uint32_t lockout_until = 0;

bool alarm_on = false, alarm_has_off = false;
uint32_t alarm_off_at = 0;
uint32_t beep_until = 0;
bool armed = true;

inline bool due(uint32_t now, uint32_t t) { return (int32_t)(now - t) >= 0; }

void push(const char *topic, const char *payload, bool retained) {
  int next = (qtail + 1) % QN;
  if (next == qhead) qhead = (qhead + 1) % QN;  // full: drop the oldest, never block
  snprintf(queue_[qtail].topic, sizeof queue_[qtail].topic, "%s", topic);
  snprintf(queue_[qtail].payload, sizeof queue_[qtail].payload, "%s", payload);
  queue_[qtail].retained = retained ? 1 : 0;
  qtail = next;
}

void push_lock_state() {
  push("home/door/state", locked ? "{\"locked\": true}" : "{\"locked\": false}", true);
}

void push_buzzer_state() {
  push("home/actuator/buzzer/state", alarm_on ? "{\"on\": true}" : "{\"on\": false}", true);
}

void push_access(const char *method, const char *user, bool success) {
  char body[110];
  if (user) snprintf(body, sizeof body, "{\"method\": \"%s\", \"user\": \"%s\", \"success\": %s}", method, user, success ? "true" : "false");
  else snprintf(body, sizeof body, "{\"method\": \"%s\", \"success\": %s}", method, success ? "true" : "false");
  push("home/door/access", body, false);
}

void set_locked(bool l, uint32_t now, long seconds) {
  bool changed = locked != l;
  locked = l;
  has_relock = !l;
  if (!l) relock_at = now + (uint32_t)seconds * 1000u;
  if (changed) push_lock_state();
}

void beep(uint32_t now, uint32_t ms) { beep_until = now + ms; }

bool pin_matches() {
  // constant time: the answer does not depend on where the first wrong digit is
  size_t n = strlen(pin_);
  unsigned diff = (unsigned)(typed_len != (int)n);
  for (size_t i = 0; i < PIN_MAX_LEN; i++) diff |= (unsigned)((i < n ? pin_[i] : 0) ^ (i < (size_t)typed_len ? typed[i] : 0));
  return n >= 4 && diff == 0;
}

const char *user_name(uint16_t id) {
  for (int i = 0; i < MAX_USERS; i++) if (users[i].used && users[i].id == id) return users[i].name;
  return 0;
}

void local_success(const char *method, const char *user, uint32_t now) {
  fails = 0;
  push_access(method, user, true);
  set_locked(false, now, UNLOCK_DEFAULT_S);
  beep(now, 150);
}

void local_failure(const char *method, uint32_t now) {
  push_access(method, 0, false);
  beep(now, 600);
  if (++fails >= MAX_FAILS) {
    lockedout = true;
    lockout_until = now + LOCKOUT_S * 1000u;
    beep(now, 1500);
  }
}

bool read_action(const char *json, char *out, int cap) {
  const char *p = strstr(json, "\"action\"");
  if (!p) return false;
  p = strchr(p + 8, ':');
  if (!p) return false;
  p = strchr(p, '"');
  if (!p) return false;
  p++;
  int i = 0;
  while (*p && *p != '"' && i < cap - 1) out[i++] = *p++;
  out[i] = 0;
  return *p == '"';
}

bool read_seconds(const char *json, long *out) {
  const char *p = strstr(json, "\"seconds\"");
  if (!p) return false;
  p = strchr(p + 9, ':');
  if (!p) return false;
  p++;
  while (*p == ' ') p++;
  char *end = 0;
  double v = strtod(p, &end);
  if (end == p || v != v || v < 1 || v > 86400) return false;
  *out = (long)v;
  return true;
}

}  // namespace

extern "C" {

void door_init(uint32_t now_ms, const char *pin) {
  (void)now_ms;
  qhead = qtail = 0;
  snprintf(pin_, sizeof pin_, "%s", pin ? pin : "");
  typed_len = 0;
  locked = true; has_relock = false;
  fails = 0; lockedout = false;
  alarm_on = false; alarm_has_off = false;
  beep_until = 0;
  armed = true;
  memset(users, 0, sizeof users);
}

void door_set_user(uint16_t id, const char *name) {
  for (int i = 0; i < MAX_USERS; i++)
    if (!users[i].used || users[i].id == id) { users[i].used = true; users[i].id = id; snprintf(users[i].name, sizeof users[i].name, "%s", name); return; }
}

void door_on_connect(void) {
  push("home/node/door/status", "{\"online\": true}", true);
  push_lock_state();
  push_buzzer_state();
}

void door_tick(uint32_t now, const DoorInputs *in) {
  if (has_relock && due(now, relock_at)) set_locked(true, now, 0);
  if (alarm_on && alarm_has_off && due(now, alarm_off_at)) { alarm_on = false; push_buzzer_state(); }
  if (lockedout && due(now, lockout_until)) { lockedout = false; fails = 0; }
  if (typed_len > 0 && due(now, typed_at + PIN_IDLE_S * 1000u)) typed_len = 0;

  if (lockedout) return;  // the fingerprint and the keypad are ignored while locked out

  if (in->finger_event == FINGER_MATCH) {
    const char *who = user_name(in->finger_id);
    local_success("fingerprint", who, now);  // an enrolled finger of nobody we know is still an enrolled finger
  } else if (in->finger_event == FINGER_NO_MATCH) {
    local_failure("fingerprint", now);
    if (lockedout) return;
  }

  char k = in->key;
  if (k >= '0' && k <= '9') {
    if (typed_len < PIN_MAX_LEN) typed[typed_len++] = k;
    typed_at = now;
  } else if (k == '*') {
    typed_len = 0;
  } else if (k == '#') {
    if (typed_len > 0) {
      bool ok = pin_matches();
      typed_len = 0;
      memset(typed, 0, sizeof typed);
      if (ok) local_success("keypad", 0, now);
      else local_failure("keypad", now);
    }
  }
}

void door_command(const char *topic, const char *payload, uint32_t now) {
  if (!topic || !payload || strlen(payload) > 100) return;
  if (strcmp(topic, "home/door/command") == 0) {
    char action[10];
    if (!read_action(payload, action, sizeof action)) return;
    if (strcmp(action, "lock") == 0) { set_locked(true, now, 0); return; }
    if (strcmp(action, "unlock") != 0) return;
    long s = UNLOCK_DEFAULT_S;
    long given = 0;
    if (read_seconds(payload, &given)) s = given;
    if (s > UNLOCK_MAX_S) s = UNLOCK_MAX_S;
    push_access("app", 0, true);
    set_locked(false, now, s);
  } else if (strcmp(topic, "home/actuator/buzzer/command") == 0) {
    char action[8];
    if (!read_action(payload, action, sizeof action)) return;
    if (strcmp(action, "off") == 0) {
      if (alarm_on) { alarm_on = false; alarm_has_off = false; push_buzzer_state(); }
    } else if (strcmp(action, "on") == 0) {
      long s = BUZZER_MAX_S, given = 0;
      if (read_seconds(payload, &given) && given < s) s = given;
      bool changed = !alarm_on;
      alarm_on = true; alarm_has_off = true; alarm_off_at = now + (uint32_t)s * 1000u;
      if (changed) push_buzzer_state();
    }
  } else if (strcmp(topic, "home/security/armed") == 0) {
    if (strstr(payload, "\"armed\"")) armed = strstr(payload, "true") != 0;
  }
}

int door_pop(char *topic, int topic_cap, char *payload, int payload_cap, int *retained) {
  if (qhead == qtail) return 0;
  snprintf(topic, topic_cap, "%s", queue_[qhead].topic);
  snprintf(payload, payload_cap, "%s", queue_[qhead].payload);
  *retained = queue_[qhead].retained;
  qhead = (qhead + 1) % QN;
  return 1;
}

void door_outputs(uint32_t now, DoorOutputs *out) {
  out->relay_on = locked ? 0 : 1;
  out->locked = locked;
  out->armed = armed;
  out->locked_out = lockedout;
  out->pin_len = (uint8_t)typed_len;
  // the buzzer: an alarm from the server, or a short beep as feedback for the person at the door
  out->buzzer_on = (alarm_on || !due(now, beep_until)) ? 1 : 0;
}

}  // extern "C"
