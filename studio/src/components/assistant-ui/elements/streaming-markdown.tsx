import {
  StreamdownTextPrimitive,
  normalizeMathDelimiters,
} from "@assistant-ui/react-streamdown";

import { code } from "@streamdown/code";
import { createMathPlugin } from "@streamdown/math";
import { mermaid } from "@streamdown/mermaid";

import "katex/dist/katex.min.css";

const math = createMathPlugin({
  singleDollarTextMath: true,
});

const plugins = { code, math, mermaid };

export function StreamingMarkdown() {
  return (
    <StreamdownTextPrimitive
      plugins={plugins}
      preprocess={normalizeMathDelimiters}
      shikiTheme={["github-light", "github-dark"]}
      className="aui-md"
    />
  );
}