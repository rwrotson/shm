// shm panel: one card per scene, the PSU estimate and the command log, all driven by the light server.
// Layers: core (data and maths) ← ui (design primitives) ← state (store, events) ← net (server)
// ← features (panel parts) ← input (pointer, keyboard) ← main, which finds the page's elements and starts them.
// Component stylesheets in cascade order (Vite bundles them into one stylesheet in this order).
import './styles/tokens.css';
import './styles/base.css';
import './styles/layout.css';
import './ui/status-dot.css';
import './ui/pixel-label.css';
import './ui/slider.css';
import './ui/tabs.css';
import './ui/list-row.css';
import './ui/toast.css';
import './features/keymap.css';
import './features/scenes/scene-card.css';
import './features/scenes/screens/screens.css';
import './features/bus.css';
import './features/psu.css';
import './features/log.css';
import { createConnection } from './features/connection.ts';
import { createKeymap } from './features/keymap.ts';
import { createLog } from './features/log.ts';
import { createPsu } from './features/psu.ts';
import { createNewButton, createScenes } from './features/scenes/index.ts';
import { bindKeyboard } from './input/keyboard.ts';
import { bindPointer } from './input/pointer.ts';
import { startPatchQueue } from './net/patch-queue.ts';
import { connect } from './net/socket.ts';
import { load } from './net/sync.ts';
import { initToast } from './ui/toast.ts';

const element = <T extends HTMLElement>(selector: string): T =>
  document.querySelector<T>(selector)!;

const root = element('#scenes');
initToast(element('#toast'));
// Listeners run in this order: cards before the log's stats, keys menu before the PSU on setup.
createScenes(root);
createNewButton(element<HTMLButtonElement>('#new-scene'));
createConnection(element('#connection'));
const keymap = createKeymap(element<HTMLDetailsElement>('#keymap'));
createPsu(element('#psu'));
createLog(element<HTMLOListElement>('#log'), element('#log-stats'));
startPatchQueue();
bindPointer(root, keymap);
bindKeyboard(root, keymap);
void load();
connect();
