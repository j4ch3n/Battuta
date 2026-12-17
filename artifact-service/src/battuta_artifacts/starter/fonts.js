const query =
  "css2?family=Gabarito:wght@400..900&family=Noto+Sans+SC:wght@400..900&family=Noto+Sans+TC:wght@400..900&display=swap";

const google = document.createElement("link");
google.rel = "stylesheet";
google.href = `https://fonts.googleapis.com/${query}`;
document.head.append(google);

fetch(`https://fonts.loli.net/${query}`)
  .then((response) => {
    if (!response.ok) throw new Error("Font mirror unavailable");
    return response.text();
  })
  .then((css) => {
    const style = document.createElement("style");
    style.textContent = css.replace(
      /(font-family:\s*['"])(Gabarito|Noto Sans SC|Noto Sans TC)(['"])/g,
      "$1$2 Mirror$3",
    );
    document.head.append(style);
  })
  .catch(() => {});
