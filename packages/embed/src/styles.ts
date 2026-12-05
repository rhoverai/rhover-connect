/**
 * The elements' one stylesheet, adopted by every shadow root as a
 * constructed stylesheet: no `<style>` element and no style attribute, so it
 * applies under a host Content Security Policy without `'unsafe-inline'`.
 *
 * Colors are Rhover's "Clear" look. Hosts brand the button with
 * `--rhover-accent`, `--rhover-radius`, `--rhover-font` and `::part(button)`;
 * the "via Rhover" mark is outside every part and keeps its own color.
 * `[data-fallback]` restores Rhover's colors when the host's fail 4.5:1;
 * `!important` inside the shadow tree wins over the host's `::part` rules.
 */

const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif';

const LIGHT =
  "--_accent:#0b6b66;--_on:#ffffff;--_text:#10222b;--_muted:#475a64;--_surface:#ffffff;--_field:#ffffff;" +
  "--_border:#cfdde1;--_control:#6c8089;--_focus:#b35900;--_danger:#b3261e;color-scheme:light";
const DARK =
  "--_accent:#6fd3c8;--_on:#062320;--_text:#e9f3f4;--_muted:#acc1c5;--_surface:#15252a;--_field:#0a1417;" +
  "--_border:#2f474d;--_control:#7b959b;--_focus:#ffbe5a;--_danger:#ffaba3;color-scheme:dark";

export const CSS = `
:host{display:inline-block;vertical-align:top}
:host(rhover-help-picker),:host(rhover-suggest){display:block}
:host([hidden]),.wrap[hidden]{display:none!important}
.wrap{${LIGHT};font-family:var(--rhover-font,${FONT});font-size:16px;line-height:1.4;text-align:start}
.wrap[data-theme=dark]{${DARK}}
@media (prefers-color-scheme:dark){.wrap[data-theme=auto]{${DARK}}}
.panel{display:grid;gap:12px;max-width:28rem;padding:16px;background:var(--_surface);color:var(--_text);border:1px solid var(--_border);border-radius:var(--rhover-radius,12px)}
.question{margin:0;font-weight:600;color:var(--_text)}
label{display:grid;gap:4px;font-weight:600;color:var(--_text)}
select{min-height:44px;width:100%;padding:8px 10px;font:inherit;font-weight:400;color:var(--_text);background:var(--_field);border:1px solid var(--_control);border-radius:8px}
button{display:inline-flex;align-items:center;justify-content:center;gap:8px;box-sizing:border-box;min-height:44px;min-width:44px;margin:0;padding:10px 18px;font:inherit;font-weight:650;cursor:pointer;color:var(--_on);background:var(--rhover-accent,var(--_accent));border:2px solid transparent;border-radius:var(--rhover-radius,8px);transition:filter .15s ease-out}
.wrap[data-ink=light] button{color:#ffffff}
.wrap[data-ink=dark] button{color:#0b1d26}
.wrap[data-fallback] button{color:var(--_on)!important;background:var(--_accent)!important;opacity:1!important;filter:none!important}
button:hover{filter:brightness(1.08)}
button:focus-visible,select:focus-visible{outline:3px solid var(--_focus);outline-offset:2px}
button[aria-disabled=true]{cursor:progress}
.spin{display:none;width:14px;height:14px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;animation:rhover-spin .8s linear infinite}
button[aria-disabled=true] .spin{display:inline-block}
@keyframes rhover-spin{to{transform:rotate(360deg)}}
.mark{display:block!important;visibility:visible!important;opacity:1!important;margin:4px 0 0!important;font:500 12px/1.4 var(--rhover-font,${FONT})!important;color:var(--_muted)!important}
.status{margin:0;font-size:14px;color:var(--_danger)}
.status:not(:empty){margin-top:6px}
.vh{position:absolute!important;width:1px;height:1px;margin:-1px;padding:0;overflow:hidden;clip-path:inset(50%);white-space:nowrap;border:0}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
@media (forced-colors:active){button{border-color:ButtonText}.mark{color:CanvasText!important}}
`;

let sheet: CSSStyleSheet | undefined;

/** The shared constructed stylesheet (one per page). */
export function styleSheet(): CSSStyleSheet {
  if (sheet === undefined) {
    sheet = new CSSStyleSheet();
    sheet.replaceSync(CSS);
  }
  return sheet;
}
