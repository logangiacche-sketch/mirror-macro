"use strict";
// Pictures from the game, saved in img/. They come from the Bee Swarm Simulator wiki; see the README.
const slug = name => name.toLowerCase().replace(/[^a-z0-9]/g, "");
/** A game picture by name: "blueberry", "Rhino Beetle", "potTacky", "fieldRose", "tokhoney". */
function art(name, cls = "") {
  if (name === "Other") return h("i.art.other", { "aria-hidden": "true" });
  if (name === "Sprinkler") name = S.config.gather.sprinkler === "None" ? "Basic Sprinkler" : S.config.gather.sprinkler;
  if (name === "Planter") name = "potPlastic";
  return h("img.art", { class: cls, src: `img/${slug(name)}.webp`, alt: "", draggable: "false" });
}
/** A nectar's symbol in its own colour. */
const NECTAR = { Comforting: "#8fd3f4", Motivating: "#c39bf0", Satisfying: "#f2b8d6", Refreshing: "#9be39a", Invigorating: "#f2847d" };
const nectarIcon = n => h("i.nectar", { title: n, style: `--n:${NECTAR[n]};--m:url(img/${n.toLowerCase()}.webp)` });
