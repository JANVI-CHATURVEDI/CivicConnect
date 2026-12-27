'use strict';

const trace = document.querySelector('[data-field-trace]');

if (trace) {
  const controls = trace.querySelector('.trace-controls');
  const buttons = Array.from(controls.querySelectorAll('[data-trace-step]'));
  const panels = Array.from(trace.querySelectorAll('[data-trace-panel]'));
  const visual = trace.querySelector('[data-trace-stage]');

  function showStage(selectedIndex) {
    visual.dataset.traceStage = String(selectedIndex);
    buttons.forEach((button, index) => {
      button.setAttribute('aria-pressed', String(index === selectedIndex));
      panels[index].hidden = index !== selectedIndex;
    });
  }

  buttons.forEach((button, index) => {
    button.addEventListener('click', () => showStage(index));
  });

  showStage(0);
  controls.hidden = false;
}
