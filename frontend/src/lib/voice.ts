// Speaking to JARVIS from the phone (Stage 2.4): push to talk. The phone records, the laptop's Whisper turns it into words,
// JARVIS answers exactly as for typed text, and the laptop's Piper reply is played here. Nothing is kept: the recording
// file is deleted as soon as it was sent, and the spoken reply is only kept on the server for 2 minutes.
import {
  RecordingPresets,
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
  useAudioPlayer,
  useAudioPlayerStatus,
  useAudioRecorder,
} from 'expo-audio';
import { File, UploadType } from 'expo-file-system';
import { useCallback, useState } from 'react';
import { Platform } from 'react-native';

import { ApiError, type Api } from './api';
import type { JarvisReply } from './types';

/** The longest recording: the server refuses longer ones too. */
export const MAX_RECORDING_SECONDS = 15;

/** The error a server answer means, in the app's words. */
export function voiceProblem(status: number, detail: string | undefined): string {
  if (status === 401) return 'The server did not accept the access token.';
  if (status === 404) return 'This server cannot take spoken questions yet. Type your question instead.';
  if (status === 413) return 'The recording was too long. Please say one short command or question.';
  if (status === 429) return 'Too many requests. Wait a moment.';
  return detail || `The server answered with an error (${status}).`;
}

async function upload(api: Api, uri: string, conversation?: string, history?: string): Promise<JarvisReply> {
  const target = api.voiceUpload(conversation, history);
  if (Platform.OS === 'web') {
    const blob = await (await fetch(uri)).blob();
    return api.jarvisVoice(blob, blob.type || 'audio/webm', conversation, history);
  }
  const file = new File(uri);
  try {
    const result = await file.upload(target.url, {
      httpMethod: 'POST',
      uploadType: UploadType.BINARY_CONTENT,
      headers: { ...target.headers, 'Content-Type': 'audio/mp4' },
    });
    let body: { detail?: string } & Partial<JarvisReply> = {};
    try {
      body = JSON.parse(result.body);
    } catch {
      // no readable body
    }
    if (result.status !== 200) throw new ApiError(result.status, voiceProblem(result.status, body.detail));
    return body as JarvisReply;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(0, 'Could not reach the server. Check the address and the Wi-Fi.');
  } finally {
    try {
      file.delete(); // never kept on the phone
    } catch {
      // already gone
    }
  }
}

/** Push to talk: start() and finish() around one question; play() speaks a reply. */
export function usePushToTalk(api: Api | null) {
  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);
  const player = useAudioPlayer();
  const playing = useAudioPlayerStatus(player).playing;
  const [recording, setRecording] = useState(false);

  /** Returns a problem to show, or null when recording has started. */
  const start = useCallback(async (): Promise<string | null> => {
    const permission = await requestRecordingPermissionsAsync();
    if (!permission.granted) return 'Jarvis needs permission to use the microphone. Allow it in the phone settings.';
    await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true });
    await recorder.prepareToRecordAsync();
    recorder.record();
    setRecording(true);
    return null;
  }, [recorder]);

  /** Stops recording and sends it. Null if nothing was recorded. */
  const finish = useCallback(
    async (conversation?: string, history?: string): Promise<JarvisReply | null> => {
      setRecording(false);
      await recorder.stop();
      await setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true });
      const uri = recorder.uri;
      if (!uri || !api) return null;
      return upload(api, uri, conversation, history);
    },
    [api, recorder],
  );

  const play = useCallback(
    async (path: string | null | undefined) => {
      if (!path || !api) return;
      const source = api.voiceAudio(path);
      if (Platform.OS === 'web') {
        // A browser cannot send the token with an audio element: fetch it, then play it from memory.
        const blob = await (await fetch(source.uri, { headers: source.headers })).blob();
        player.replace({ uri: URL.createObjectURL(blob) });
      } else {
        player.replace(source);
      }
      player.play();
    },
    [api, player],
  );

  const stopSpeaking = useCallback(() => player.pause(), [player]);

  return { recording, start, finish, play, speaking: playing, stopSpeaking };
}
