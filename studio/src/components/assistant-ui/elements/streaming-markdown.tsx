import { memo } from "react";
import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";
import { math } from "@streamdown/math";
import { mermaid } from "@streamdown/mermaid";
import type { TextMessagePartComponent } from "@assistant-ui/react";

const plugins = { code, math, mermaid };

export const StreamingMarkdown: TextMessagePartComponent = memo(
  function StreamingMarkdown({ text, status }) {
    return (
      <Streamdown
        mode="streaming"
        plugins={plugins}
        isAnimating={status.type === "running"}
        className="min-w-0 text-sm leading-relaxed"
      >
        {text}
      </Streamdown>
    );
  },
);