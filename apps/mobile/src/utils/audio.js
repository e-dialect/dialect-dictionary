// All callers of this helper share one preview player.
let active = null;
let generation = 0;

export function validSource(value) {
  const source = typeof value === 'string' ? value.trim() : '';
  return source === 'null' ? '' : source;
}

export const audioGeneration = () => generation;

function release(session, status = 'idle') {
  if (active !== session) return;
  active = null;
  session.dispose();
  session.onState({ status, src: session.src });
}

export function stopAudio(owner) {
  if (owner === undefined) generation += 1;
  if (active && (owner === undefined || active.owner === owner)) release(active);
}

/** Repeating the same preview stops it; a different preview replaces it. */
export function playAudio(src, warn = true, { owner, onState = () => {} } = {}) {
  if (!src || src === 'null') {
    if (warn) uni.showToast({ title: '暂无可播放的录音', icon: 'none' });
    return;
  }
  if (active && active.src === src && active.owner === owner) {
    stopAudio(owner);
    return;
  }
  stopAudio();
  const session = { src, owner, onState };
  active = session;
  const fail = () => {
    if (active !== session) return;
    release(session, 'error');
    uni.showToast({ title: '播放失败，请再点一次重试', icon: 'none' });
  };
  const playing = () => {
    if (active !== session) return;
    onState({ status: 'playing', src });
    if (owner === undefined) uni.showToast({ title: '正在播放，再点停止', icon: 'none' });
  };
  const ended = () => release(session);
  // #ifdef H5
  // uni resolves root-relative API paths under /mobile/ and discards play() rejections.
  if (typeof window !== 'undefined' && window.Audio) {
    const audio = new window.Audio(src);
    session.dispose = () => {
      audio.pause();
      audio.removeAttribute('src');
      audio.load();
    };
    audio.addEventListener('playing', playing);
    audio.addEventListener('ended', ended);
    audio.addEventListener('error', fail);
    onState({ status: 'loading', src });
    try {
      Promise.resolve(audio.play()).catch(fail);
    } catch {
      fail();
    }
    return;
  }
  // #endif
  const audio = uni.createInnerAudioContext();
  session.dispose = () => {
    audio.stop();
    audio.destroy();
  };
  audio.onPlay(playing);
  audio.onEnded(ended);
  audio.onError(fail);
  audio.onStop(ended);
  onState({ status: 'loading', src });
  audio.src = src;
  try {
    audio.play();
  } catch {
    fail();
  }
}
