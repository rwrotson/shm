// The NEW draft card: a client-only card at the end of the grid with a NAME field, the KIND toggle
// (ZIGBEE or STRIP), CREATE and CANCEL. Nothing is sent until CREATE; the card survives a rebuild of the
// grid while it is open and is dropped once its scene exists.
import { markup } from '../../ui/html.ts';
import { shortcutLabel } from '../../ui/shortcut.ts';
import { newSceneShortcut } from '../parameters.ts';
import { rowButton, rowCell } from '../../ui/list-row.ts';
import { pixelText } from '../../ui/pixel-label.ts';
import { observeTitle } from '../../ui/whole-pixel.ts';
import { stopResizeWithin } from '../../ui/resize.ts';
import type { SceneKind } from '../../core/types.ts';
import { errorMessage } from '../../net/http.ts';
import { createScene } from '../../net/setup.ts';
import { on } from '../../state/events.ts';
import { MAX_SCENES, SCENE_NAME_LENGTH, store } from '../../state/store.ts';
import { notify } from '../../ui/toast.ts';

const KINDS: SceneKind[] = ['zigbee', 'strip'];

let element: HTMLElement | null = null;
let grid: HTMLElement | null = null;
let busy = false;

const draftMarkup = (): string =>
  markup`<div class="card-top"><div class="scene-heading"><h2>${pixelText('NEW SCENE')}</h2></div></div>
  <div class="draft-body">
    <label class="list-row name-row">${rowCell('row-index', 'NAME')}<input class="name-input" data-key="draft-name" data-action="name" maxlength="${SCENE_NAME_LENGTH}" spellcheck="false" autocomplete="off" aria-label="NEW SCENE NAME"></label>
    <div class="row-line">${KINDS.map((kind) =>
      rowButton({
        className: 'list-row row-button kind-row',
        key: `kind:${kind}`,
        action: 'kind',
        attrs: { 'data-kind': kind, 'aria-pressed': false, 'aria-label': `KIND ${kind}` },
        content: rowCell('row-name', kind.toUpperCase()),
      }),
    ).join('')}</div>
    <div class="row-line button-line">${rowButton({
      className: 'list-row row-button add-row',
      key: 'draft-create',
      action: 'create',
      attrs: { 'aria-label': 'CREATE SCENE' },
      content: pixelText('CREATE'),
    })}${rowButton({
      className: 'list-row row-button',
      key: 'draft-cancel',
      action: 'cancel',
      attrs: { 'aria-label': 'CANCEL NEW SCENE' },
      content: pixelText('CANCEL'),
    })}</div>
  </div>`;

const field = (): HTMLInputElement => element!.querySelector<HTMLInputElement>('.name-input')!;

function show(): void {
  const draft = store.newScene;
  if (!element || !draft) return;
  field().value = draft.name;
  for (const button of element.querySelectorAll<HTMLElement>('[data-action="kind"]'))
    button.setAttribute('aria-pressed', String(button.dataset.kind === draft.kind));
  for (const button of element.querySelectorAll<HTMLButtonElement>('button'))
    button.disabled = busy;
  field().disabled = busy;
}

async function create(): Promise<void> {
  const draft = store.newScene;
  if (!draft || busy) return;
  const name = draft.name.trim();
  if (!name) {
    notify('NAME THE SCENE');
    field().focus({ preventScroll: true });
    return;
  }
  busy = true;
  show();
  try {
    await createScene(name, draft.kind);
  } catch (error) {
    notify(errorMessage(error));
  } finally {
    busy = false;
  }
  // On success the draft is already gone (`created`); a refusal keeps it for another try.
  if (store.newScene) {
    show();
    field().focus({ preventScroll: true });
  }
}

// Drops the draft and its resize observations (the card title) before the card leaves the DOM.
function discardDraft(): void {
  store.newScene = null;
  if (element) {
    stopResizeWithin(element);
    element.remove();
  }
  element = null;
}

function cancelDraft(): void {
  if (busy) return;
  discardDraft();
}

// Appends the draft card when one is open and there is room for its scene.
export function mountDraft(root: HTMLElement): void {
  grid = root;
  element = null;
  if (store.newScene && store.ids.length >= MAX_SCENES) store.newScene = null;
  if (!store.newScene) return;
  element = document.createElement('article');
  element.className = 'scene-card scene-draft';
  element.setAttribute('aria-label', 'New scene');
  element.innerHTML = draftMarkup();
  element.addEventListener('input', ({ target }) => {
    if (target === field() && store.newScene) store.newScene.name = field().value;
  });
  element.addEventListener('click', ({ target }) => {
    const button = (target as HTMLElement).closest<HTMLElement>('[data-action]');
    if (!button) return;
    const { action, kind } = button.dataset;
    if (action === 'kind' && store.newScene && !busy) {
      store.newScene.kind = kind as SceneKind;
      show();
    } else if (action === 'create') void create();
    else if (action === 'cancel') cancelDraft();
  });
  root.append(element);
  observeTitle(element.querySelector<HTMLElement>('.card-top')!);
  show();
}

// NEW (button or N): opens the draft, or focuses the one that is open.
export function openDraft(): void {
  if (!grid || !store.setup || store.ids.length >= MAX_SCENES) return;
  if (!element) {
    store.newScene = { name: '', kind: 'zigbee' };
    mountDraft(grid);
  }
  field().focus({ preventScroll: true });
  element!.scrollIntoView({ block: 'nearest' });
}

// Esc in the draft cancels it; Enter in NAME creates the scene.
export const draftKey = (event: KeyboardEvent, target: HTMLElement): boolean => {
  if (!target.closest('.scene-draft')) return false;
  if (event.key === 'Escape') cancelDraft();
  else if (event.key === 'Enter' && target.matches('.name-input')) void create();
  else return false;
  event.preventDefault();
  return true;
};

on('created', () => {
  busy = false;
  discardDraft();
});

// The header's NEW button: its N keycap and label, disabled at the server's limit of scenes.
export function createNewButton(button: HTMLButtonElement): void {
  button.innerHTML = markup`<span class="key-icon" aria-hidden="true">${pixelText('N')}</span>${shortcutLabel(newSceneShortcut)}`;
  button.disabled = true;
  button.addEventListener('click', openDraft);
  on('setup', () => {
    button.disabled = store.ids.length >= MAX_SCENES;
  });
}
