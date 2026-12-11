import { api } from "../api.js";
import { state, update } from "../state.js";
import { refreshSession } from "../main.js";

export async function solo(sid) {
  const states = state.session.states;
  const enabledNow = state.session.streams
    .filter((s) => states[s.id].enabled).map((s) => s.id);
  const isSoloed = enabledNow.length === 1 && enabledNow[0] === sid
    && state.visSnapshot?.length;
  if (isSoloed) {                       // solo again -> restore PREVIOUS set
    for (const s of state.session.streams)
      await api.patchStream(s.id,
        { enabled: state.visSnapshot.includes(s.id) });
    update({ visSnapshot: null });
  } else {
    // soloing B while A is soloed keeps the ORIGINAL pre-solo set, and an
    // empty snapshot would restore to zero visible streams (finding 6)
    if (!state.visSnapshot?.length) update({ visSnapshot: enabledNow });
    for (const s of state.session.streams)
      await api.patchStream(s.id, { enabled: s.id === sid });
  }
  await refreshSession();
}
