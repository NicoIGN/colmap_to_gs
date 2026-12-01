// Panneau flottant des attributs d'un point vectoriel, affiché au survol puis masqué à la sortie.

const MAX_ROWS = 50;

export function createFeaturePanel(container) {
  const element = document.createElement("div");
  element.className = "feature-panel";
  element.hidden = true;
  container.appendChild(element);

  return {
    show(attributes, x, y) {
      const rows = Object.entries(attributes).filter(([, value]) => !(value instanceof Uint8Array));
      const table = document.createElement("table");
      for (const [key, value] of rows.slice(0, MAX_ROWS)) {
        const row = table.insertRow();
        row.insertCell().textContent = key;
        row.insertCell().textContent = value === null || value === undefined ? "" : String(value);
      }
      element.replaceChildren(rows.length ? table : "Aucun attribut");
      element.style.left = `${x + 14}px`;
      element.style.top = `${y + 14}px`;
      element.hidden = false;
    },
    hide() {
      element.hidden = true;
    },
  };
}
