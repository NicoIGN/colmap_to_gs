// getFocus() renvoie { min, max, recenter } en repère scène, ou null. recenter = true : pas d'emprise (splats),
// la vue se recentre sur le point sans changer de cadrage.
export function createLayerManager(container, { onFocus } = {}) {
  const layers = new Map();

  // Double-clic sur une ligne : clics sur case ou bouton exclus (ils modifient la couche).
  function bindFocus(element, layer) {
    element.addEventListener("dblclick", (event) => {
      if (event.target.closest("input, button")) return;
      const focus = layer.getFocus?.() ?? null;
      if (focus) onFocus?.(focus);
    });
  }

  function makeToggle(name, visible, onChange, className = "check") {
    const label = document.createElement("label");
    label.className = className;
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = visible;
    input.addEventListener("change", () => onChange(input.checked));
    label.append(input, document.createTextNode(name));
    return label;
  }

  function makeRemoveButton(layer) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "remove-btn";
    button.title = `Supprimer : ${layer.name}`;
    button.textContent = "×";
    button.addEventListener("click", () => removeLayer(layer));
    return button;
  }

  // Couche à plat : un seul bouton de mise en évidence pour tous les enfants.
  function makeHighlightButton(layer, children) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "highlight-btn";
    const on = children.every((child) => child.highlighted);
    button.title = `Mettre en évidence : ${layer.name}`;
    button.setAttribute("aria-pressed", String(on));
    button.textContent = "◎";
    button.addEventListener("click", () => {
      for (const child of children) {
        child.highlighted = !on;
        child.setHighlight(child.highlighted);
      }
      render();
    });
    return button;
  }

  function removeLayer(layer) {
    if (layers.get(layer.id) !== layer) return;
    layers.delete(layer.id);
    layer.onRemove?.();
    render();
  }

  function render() {
    container.replaceChildren();
    for (const layer of layers.values()) {
      if (layer.children) {
        const group = document.createElement("div");
        group.className = "layer-group";
        const allVisible = layer.visible && layer.children.every((child) => child.visible);
        const partiallyVisible =
          layer.visible && layer.children.some((child) => child.visible) && !allVisible;
        const master = makeToggle(layer.name, allVisible, (visible) => {
          layer.visible = visible;
          if (visible) {
            for (const child of layer.children) child.visible = true;
          }
          updateGroup(layer);
          render();
        });
        const masterInput = master.querySelector("input");
        masterInput.indeterminate = partiallyVisible;
        const head = document.createElement("div");
        head.className = "layer-head";
        const highlightable = layer.children.filter((child) => child.setHighlight);
        if (layer.flat && highlightable.length) {
          head.append(master, makeHighlightButton(layer, highlightable), makeRemoveButton(layer));
        } else {
          head.append(master, makeRemoveButton(layer));
        }
        bindFocus(head, layer);
        group.appendChild(head);
        if (layer.flat) {
          container.appendChild(group);
          continue;
        }

        const options = document.createElement("div");
        options.className = layer.compact ? "layer-group-options compact" : "layer-group-options";
        for (const child of layer.children) {
          const toggle = makeToggle(child.name, child.visible, (visible) => {
            child.visible = visible;
            child.setVisible(layer.visible && visible);
            render();
          });
          if (!child.setHighlight) {
            bindFocus(toggle, layer);
            options.appendChild(toggle);
            continue;
          }
          const row = document.createElement("div");
          row.className = "layer-option";
          bindFocus(row, layer);
          const button = document.createElement("button");
          button.type = "button";
          button.className = "highlight-btn";
          button.title = `Mettre en évidence : ${child.name}`;
          button.setAttribute("aria-pressed", String(child.highlighted));
          button.textContent = "◎";
          button.addEventListener("click", () => {
            child.highlighted = !child.highlighted;
            child.setHighlight(child.highlighted);
            render();
          });
          row.append(toggle, button);
          options.appendChild(row);
        }
        group.appendChild(options);
        container.appendChild(group);
      } else {
        const head = document.createElement("div");
        head.className = "layer-head";
        head.append(
          makeToggle(layer.name, layer.visible, (visible) => {
            layer.visible = visible;
            layer.setVisible(visible);
          }),
          makeRemoveButton(layer)
        );
        bindFocus(head, layer);
        container.appendChild(head);
      }
    }
    container.parentElement.hidden = layers.size === 0;
  }

  function updateGroup(group) {
    for (const child of group.children) {
      child.setVisible(group.visible && child.visible);
    }
  }

  return {
    add({ id, name, visible = true, setVisible, onRemove, getFocus }) {
      if (layers.has(id)) throw new Error(`Couche déjà enregistrée : ${id}`);
      const layer = { id, name, visible, setVisible, onRemove, getFocus };
      layers.set(id, layer);
      render();
      return () => {
        if (layers.get(id) === layer) {
          layers.delete(id);
          render();
        }
      };
    },
    addGroup({ id, name, children, visible = true, compact = false, flat = false, onRemove, getFocus }) {
      if (layers.has(id)) throw new Error(`Couche déjà enregistrée : ${id}`);
      const group = {
        id,
        name,
        visible,
        compact,
        flat,
        onRemove,
        getFocus,
        children: children.map((child) => ({
          ...child,
          visible: child.visible ?? true,
          highlighted: false,
        })),
      };
      layers.set(id, group);
      updateGroup(group);
      render();
      return () => {
        if (layers.get(id) === group) {
          layers.delete(id);
          render();
        }
      };
    },
    clear() {
      layers.clear();
      render();
    },
    get size() {
      return layers.size;
    },
  };
}
