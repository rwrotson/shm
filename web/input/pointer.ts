// Pointer and form events of the scene grid: faders, tabs, screen buttons, power and scene selection.
import type { SceneId } from "../core/types.ts";
import type { Keymap } from "../features/keymap.ts";
import { screenAction, setScreen } from "../features/screens/controller.ts";
import { cardState, changeScene, type ScreenName, store } from "../state/store.ts";
import { setSlider } from "./sliders.ts";

export function bindPointer(root: HTMLElement, keymap: Keymap): void {
  root.addEventListener("input", (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement)) return;
    if (input.classList.contains("name-input")) {
      cardState(input.closest<HTMLElement>(".scene-card")!.dataset.scene!).saveName = input.value;
      return;
    }
    if (input.type !== "range") return;
    setSlider(input, input.valueAsNumber);
  });

  root.addEventListener("click", (event) => {
    const target = event.target as HTMLElement;
    const tab = target.closest<HTMLButtonElement>("button.scene-tab");
    if (tab) {
      setScreen(tab.closest<HTMLElement>(".scene-card")!.dataset.scene!, tab.dataset.screen as ScreenName);
      return;
    }
    const action = target.closest<HTMLElement>(".screen [data-action]");
    if (action) {
      void screenAction(action);
      return;
    }
    const button = target.closest<HTMLButtonElement>("button.power");
    if (button && store.states) {
      const id = button.dataset.scene as SceneId;
      changeScene(id, { power: !store.states[id].power });
    }
  });

  // Focus anywhere in a card selects it; the selection stays while focus is outside the cards.
  root.addEventListener("focusin", (event) => {
    const card = (event.target as HTMLElement).closest<HTMLElement>(".scene-card");
    if (!card) return;
    root.querySelector<HTMLElement>(".scene-card.is-selected")?.classList.remove("is-selected");
    store.selectedSceneId = card.dataset.scene as SceneId;
    card.classList.add("is-selected");
  });

  document.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (!target.closest(".keymap")) keymap.menu.open = false;
  });
}
