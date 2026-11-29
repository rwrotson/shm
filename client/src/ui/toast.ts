// A short status message at the bottom of the window (initToast gives it its element).
let toast: HTMLElement | null = null;
let timer: ReturnType<typeof setTimeout> | undefined;

export const initToast = (element: HTMLElement): void => {
  toast = element;
};

export function notify(message: string): void {
  if (!toast) return;
  const element = toast;
  element.textContent = message;
  element.classList.add('visible');
  clearTimeout(timer);
  timer = setTimeout(() => element.classList.remove('visible'), 3500);
}
