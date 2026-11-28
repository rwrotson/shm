// shm panel: one card per scene, the PSU estimate and the command log, all driven by the light server.
// Layers: core (data and maths) ← ui (design primitives) ← state (store, events) ← net (server)
// ← features (panel parts) ← input (pointer, keyboard) ← main, which finds the page's elements and starts them.
import { createConnection } from "./features/connection.ts";
import { createKeymap } from "./features/keymap.ts";
import { createLog } from "./features/log.ts";
import { createPsu } from "./features/psu.ts";
import { createScenes } from "./features/scenes.ts";
import { bindKeyboard } from "./input/keyboard.ts";
import { bindPointer } from "./input/pointer.ts";
import { startPatchQueue } from "./net/patch-queue.ts";
import { connect } from "./net/socket.ts";
import { load } from "./net/sync.ts";
import { initToast } from "./ui/toast.ts";

const element = <T extends HTMLElement>(selector: string): T => document.querySelector<T>(selector)!;

const root = element("#scenes");
initToast(element("#toast"));
// Listeners run in this order: cards before the log's stats, keys menu before the PSU on setup.
createScenes(root);
createConnection(element("#connection"));
const keymap = createKeymap(element<HTMLDetailsElement>("#keymap"));
createPsu(element("#psu"));
createLog(element<HTMLOListElement>("#log"), element("#log-stats"));
startPatchQueue();
bindPointer(root, keymap);
bindKeyboard(root, keymap);
void load();
connect();
