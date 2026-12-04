// TIME: the schedule list and the entry editor (HOUR, MIN and ACTION faders, day toggles, buttons).
import { markup } from '../../../ui/html.ts';
import type { components } from '../../../core/generated/schema.js';
import type { Library } from '../../../core/types.ts';
import { MIDI_MAX } from '../../../core/midi.ts';
import { pixelText } from '../../../ui/pixel-label.ts';
import { hint, rowButton, rowCell, rowLine } from '../../../ui/list-row.ts';
import { observeScales } from '../../../ui/scale-observer.ts';
import { type FaderSpec, showFader, sliderRow, zoneTicks } from '../../../ui/slider.ts';
import { notify } from '../../../ui/toast.ts';
import { zoneFaderPosition, zoneOf } from '../../../ui/zone-fader.ts';
import { createScheduleEntry, request } from '../../../net/library.ts';
import { type Draft, store } from '../../../state/store.ts';
import { actionLabel, actionOptions, DAYS, pad } from './model.ts';
import { type ScreenContext, type ScreenModule, showMarkup } from './screen.ts';

const pendingWrites = new WeakSet<Draft>();
type EntryInput = components['schemas']['ScheduleEntryInput'];
const createAttempts = new WeakMap<Draft, { key: string; body: EntryInput }>();

function daysLabel(days: number[], prefix: string): string {
  return markup`<span class="row-days">${DAYS.map(
    (day, i) =>
      markup`<span class="${days.includes(i) ? 'is-on' : ''}" data-day="${prefix}${i}">${pixelText(day)}</span>`,
  ).join('')}</span>`;
}

function timeListMarkup(library: Library, sceneId: string): string {
  const entries = library.schedule[sceneId] ?? [];
  const rows = entries.map((entry) =>
    rowLine(
      rowButton({
        className: `list-row entry-row${entry.enabled ? '' : ' is-disabled'}`,
        key: `entry:${entry.id}`,
        action: 'edit',
        attrs: {
          'data-entry': entry.id,
          'aria-label': `EDIT ${entry.time} ${actionLabel(entry.action)}${entry.enabled ? '' : ' PAUSED'}`,
        },
        content: `${rowCell('row-time', entry.time)}${daysLabel(entry.days, '')}${rowCell('row-value', actionLabel(entry.action))}`,
      }),
    ),
  );
  const add =
    entries.length < library.max_schedule
      ? rowLine(
          rowButton({
            className: 'list-row add-row',
            key: 'add',
            action: 'add',
            attrs: { 'aria-label': 'ADD ENTRY' },
            content: pixelText('ADD'),
          }),
        )
      : '';
  return `${rows.join('') || hint('NO ENTRIES')}${add}`;
}

// `sliders` are the HOUR, MIN and ACTION fader rows.
function timeEditorMarkup(draft: Draft, sliders: string): string {
  const button = (key: string, label: string, attrs: Record<string, boolean> = {}) =>
    rowButton({
      className: 'list-row row-button',
      key,
      action: key,
      attrs,
      content: pixelText(label),
    });
  const days = DAYS.map((day, i) =>
    rowButton({
      className: 'day-toggle',
      key: `day:${i}`,
      action: 'day',
      attrs: {
        'data-day': i,
        'aria-pressed': draft.days.includes(i),
        'aria-label': `DAY ${i + 1}`,
      },
      content: pixelText(day),
    }),
  ).join('');
  return `${sliders}${rowLine(days, 'day-line')}
    <div class="row-line button-line">
      ${button('enabled', draft.enabled ? 'ON' : 'OFF', { 'aria-pressed': draft.enabled })}
      ${button('store', 'SAVE')}
      ${draft.id ? button('remove', 'DEL') : ''}
      ${button('back', 'BACK')}
    </div>`;
}

// The editor faders: HOUR 0–23, MIN 0–59 and ACTION split into OFF and one zone per preset slot.
type EditorContext = ScreenContext & { draft: Draft };
const clock = (field: 'hour' | 'minute'): FaderSpec<EditorContext> => ({
  field,
  view: ({ draft }) => ({
    position: draft[field],
    text: pad(draft[field]),
    valueText: pad(draft[field]),
  }),
  input: (position, { draft }) => {
    draft[field] = Math.round(position);
  },
});
const action: FaderSpec<EditorContext> = {
  field: 'action',
  view: ({ draft, card, library }) => {
    const options = actionOptions(library.slots);
    const index = Math.max(
      0,
      options.findIndex((option) => JSON.stringify(option) === JSON.stringify(draft.action)),
    );
    const position = zoneFaderPosition(card.positions.action, index, options.length);
    return { position, text: actionLabel(draft.action), valueText: actionLabel(draft.action) };
  },
  input: (position, { draft, card, library }) => {
    card.positions.action = position;
    const options = actionOptions(library.slots);
    draft.action = options[zoneOf(position, options.length)];
  },
};
const editorFaders: FaderSpec<EditorContext>[] = [clock('hour'), clock('minute'), action];
const MAX: Record<string, number> = { hour: 23, minute: 59, action: MIDI_MAX };
const LABELS: Record<string, string> = { hour: 'HOUR', minute: 'MIN', action: 'ACTION' };

function editorSliders(context: ScreenContext): string {
  return editorFaders
    .map(({ field }) =>
      sliderRow({
        field,
        label: pixelText(LABELS[field]),
        scene: context.id,
        ariaLabel: LABELS[field],
        max: MAX[field],
        step: 1,
        ticks: field === 'action' ? zoneTicks(actionOptions(context.library.slots).length) : '',
      }),
    )
    .join('');
}

const withDraft = (context: ScreenContext): EditorContext | null =>
  context.card.draft ? { ...context, draft: context.card.draft } : null;

function updateEditor(context: EditorContext): void {
  const { element, draft } = context;
  const pending = pendingWrites.has(draft);
  const focused = document.activeElement;
  for (const spec of editorFaders) {
    const input = element.querySelector<HTMLInputElement>(`input[data-field="${spec.field}"]`)!;
    input.disabled = pending;
    showFader(spec, input, context);
  }
  element
    .querySelectorAll<HTMLElement>('.day-toggle')
    .forEach((day) =>
      day.setAttribute('aria-pressed', String(draft.days.includes(Number(day.dataset.day)))),
    );
  const enabled = element.querySelector<HTMLElement>('[data-action="enabled"]')!;
  enabled.setAttribute('aria-pressed', String(draft.enabled));
  enabled.innerHTML = pixelText(draft.enabled ? 'ON' : 'OFF');
  for (const button of element.querySelectorAll<HTMLButtonElement>(
    '.day-toggle, [data-action="enabled"], [data-action="store"], [data-action="remove"]',
  ))
    button.disabled = pending;
  if (focused && element.contains(focused) && focused.matches(':disabled'))
    element.querySelector<HTMLElement>('[data-action="back"]')?.focus({ preventScroll: true });
}

// An editor fader moved.
export function editorInput(context: ScreenContext, field: string, position: number): void {
  const editor = withDraft(context);
  if (!editor) return;
  if (!pendingWrites.has(editor.draft))
    editorFaders.find((spec) => spec.field === field)!.input(position, editor);
  updateEditor(editor);
}

function openEntry(context: ScreenContext, entryId: string | null): void {
  const { id, card, library } = context;
  const entry = entryId ? library.schedule[id]?.find((item) => item.id === entryId) : undefined;
  const [hour, minute] = (entry?.time ?? '07:00').split(':').map(Number);
  card.draft = {
    id: entry?.id ?? null,
    hour,
    minute,
    days: entry ? [...entry.days] : [0, 1, 2, 3, 4, 5, 6],
    action: entry?.action ?? { preset: 1 },
    enabled: entry?.enabled ?? true,
  };
  card.positions.action = undefined;
  context.redraw();
  context.element
    .querySelector<HTMLElement>('input[data-field="hour"]')
    ?.focus({ preventScroll: true });
}

function closeEntry(context: ScreenContext): void {
  const { card, element } = context;
  const draft = card.draft;
  card.draft = null;
  card.markup = null;
  context.redraw();
  const key = draft?.id ? `entry:${draft.id}` : 'add';
  (
    element.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`) ??
    element.querySelector<HTMLElement>('button')
  )?.focus({ preventScroll: true });
}

async function writeEntry(context: EditorContext, write: () => Promise<boolean>): Promise<void> {
  const { card, draft } = context;
  pendingWrites.add(draft);
  try {
    context.redraw();
    if ((await write()) && card.draft === draft) closeEntry(context);
  } finally {
    pendingWrites.delete(draft);
    if (card.draft === draft) context.redraw();
  }
}

function entryLog(operation: '+' | '=', body: EntryInput): string {
  return `time${operation} ${body.time}${body.enabled ? '' : ' paused'} ${actionLabel(body.action)}`;
}

async function saveEntry(context: EditorContext, body: EntryInput): Promise<boolean> {
  const { id, card, draft } = context;
  if (!draft.id) {
    const target = store.mutationTarget;
    if (!target) return false;
    const attempt = createAttempts.get(draft) ?? {
      key: Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
        byte.toString(16).padStart(2, '0'),
      ).join(''),
      body,
    };
    createAttempts.set(draft, attempt);
    // The server compares the original input when a key is replayed.
    const created = await createScheduleEntry(
      id,
      attempt.body,
      entryLog('+', attempt.body),
      attempt.key,
    );
    if (!created.ok) {
      if (created.invalidInput) createAttempts.delete(draft);
      return false;
    }
    if (card.draft !== draft || store.mutationTarget !== target) return false;
    createAttempts.delete(draft);
    if (JSON.stringify(attempt.body) === JSON.stringify(body)) return true;
    draft.id = created.value;
    context.redraw();
  }
  return request(id, 'PUT', `/schedule/${draft.id}`, body, entryLog('=', body));
}

function storeEntry(context: EditorContext): void | Promise<void> {
  const { draft } = context;
  if (!draft.days.length) {
    notify('PICK AT LEAST ONE DAY');
    return;
  }
  const body = {
    time: `${pad(draft.hour)}:${pad(draft.minute)}`,
    days: [...draft.days],
    action: { ...draft.action },
    enabled: draft.enabled,
  } satisfies EntryInput;
  return writeEntry(context, () => saveEntry(context, body));
}

// BACK and Esc stay available while the editor's other controls are locked.
const editing =
  (run: (context: EditorContext, button: HTMLElement) => void | Promise<void>) =>
  (button: HTMLElement, context: ScreenContext) => {
    const editor = withDraft(context);
    if (editor && !pendingWrites.has(editor.draft)) return run(editor, button);
  };

export const time: ScreenModule = {
  render: (context) => {
    const editor = withDraft(context);
    if (!editor) return showMarkup(context, timeListMarkup(context.library, context.id));
    const form = context.element.querySelector('.time-editor');
    if (!form || Boolean(form.querySelector('[data-action="remove"]')) !== Boolean(editor.draft.id))
      showMarkup(
        context,
        markup`<div class="time-editor">${timeEditorMarkup(editor.draft, editorSliders(context))}</div>`,
        observeScales,
      );
    updateEditor(editor);
  },
  actions: {
    add: (_button, context) => openEntry(context, null),
    edit: (button, context) => openEntry(context, button.dataset.entry ?? null),
    day: editing((context, button) => {
      const { draft } = context;
      const day = Number(button.dataset.day);
      draft.days = draft.days.includes(day)
        ? draft.days.filter((item) => item !== day)
        : [...draft.days, day].sort();
      updateEditor(context);
    }),
    enabled: editing((context) => {
      context.draft.enabled = !context.draft.enabled;
      updateEditor(context);
    }),
    store: editing(storeEntry),
    remove: editing((context) => {
      const { id, draft } = context;
      if (!draft.id) return;
      return writeEntry(context, () =>
        request(
          id,
          'DELETE',
          `/schedule/${draft.id}`,
          undefined,
          `time- ${pad(draft.hour)}:${pad(draft.minute)}`,
        ),
      );
    }),
    back: (_button, context) => closeEntry(context),
  },
  // Esc leaves the editor first.
  escape: (context) => {
    if (!context.card.draft) return false;
    closeEntry(context);
    return true;
  },
};
