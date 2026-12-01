const recordMarkdown = window.markdownit();

customElements.define("hiraku-record", class extends HTMLElement {
  static observedAttributes = ["data-source", "data-revision"];

  request;

  connectedCallback() {
    this.renderRecord();
  }

  attributeChangedCallback(_name, previous, next) {
    if (this.isConnected && previous !== next) this.renderRecord();
  }

  async renderRecord() {
    this.request?.abort();
    this.request = new AbortController();
    const { signal } = this.request;
    try {
      const root = new URL(this.dataset.root, window.location.origin);
      const response = await fetch(new URL(this.dataset.source, root), { signal });
      if (!response.ok) throw new Error("Record request failed");

      const markdown = (await response.text())
        .replace(/^-{3,}[ \t]*\r?\n(?:[\s\S]*?\n)?-{3,}[ \t]*(?:\r?\n|$)/, "");
      if (signal.aborted) return;
      if (!markdown.trim()) {
        this.textContent = "This record has no Markdown.";
        return;
      }

      // Markdown-it escapes raw HTML and rejects unsafe link schemes by default.
      const template = document.createElement("template");
      template.innerHTML = recordMarkdown.render(markdown);
      for (const element of template.content.querySelectorAll("a[href], img[src]")) {
        const attribute = element.matches("img") ? "src" : "href";
        const value = element.getAttribute(attribute);
        if (attribute === "href" && value.startsWith("#")) continue;
        const url = URL.canParse(value, response.url) ? new URL(value, response.url) : null;
        if (!url || (url.origin === root.origin && !url.pathname.startsWith(root.pathname))) {
          element.removeAttribute(attribute);
        } else {
          element.setAttribute(attribute, url.href);
        }
      }
      this.replaceChildren(template.content);
    } catch {
      if (!signal.aborted) this.textContent = "Could not load this record.";
    }
  }
});
