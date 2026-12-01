// CONF: the scene's devices. Zigbee lamps can be disabled at runtime; strips are read-only.
import { markup } from '../../../ui/html.ts';
import type { SceneConfig, SceneState } from '../../../core/types.ts';
import { heading, hint, rowButton, rowCell, rowLine } from '../../../ui/list-row.ts';
import { changeScene } from '../../../state/store.ts';
import { slotLabel } from './model.ts';
import { type ScreenModule, showMarkup } from './screen.ts';

function confMarkup(
  scene: Pick<SceneConfig, 'kind' | 'devices' | 'strips'>,
  state: Pick<SceneState, 'disabled'>,
): string {
  const rows =
    scene.kind === 'zigbee'
      ? scene.devices.map((device, i) => {
          const off = state.disabled.includes(device);
          return rowLine(
            rowButton({
              className: `list-row device-row${off ? ' is-disabled' : ''}`,
              key: `device:${i}`,
              action: 'device',
              attrs: {
                'data-device': device,
                'aria-pressed': !off,
                'aria-label': `LAMP ${i + 1} ${device} ${off ? 'DISABLED' : 'ENABLED'}`,
              },
              content: `${rowCell('row-index', slotLabel(i + 1))}${rowCell('row-name', device.toUpperCase())}${rowCell('row-value', off ? 'OFF' : 'ON')}`,
            }),
          );
        })
      : (scene.strips ?? scene.devices.map((id) => ({ id, leds: 0 }))).map((strip, i) =>
          rowLine(
            markup`<div class="list-row device-row is-static">${rowCell('row-index', slotLabel(i + 1))}` +
              `${rowCell('row-name', strip.id.toUpperCase())}${rowCell('row-value', strip.leds ? `${strip.leds} LED` : '')}</div>`,
          ),
        );
  return `${heading('DEVICES')}${rows.join('')}${hint('ADD: SETUP.TOML')}`;
}

export const conf: ScreenModule = {
  render: (context) => showMarkup(context, confMarkup(context.scene, context.state)),
  actions: {
    // A disabled lamp gets no commands and is never lit by MASK.
    device: (button, { id, state }) => {
      const device = button.dataset.device!;
      const disabled = state.disabled.includes(device)
        ? state.disabled.filter((item) => item !== device)
        : [...state.disabled, device];
      state.active = state.active.filter((item) => !disabled.includes(item));
      changeScene(id, { disabled: state.devices.filter((item) => disabled.includes(item)) });
    },
  },
};
