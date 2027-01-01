import { defineConfig } from "vitest/config";
export default defineConfig({
  base: "/workspace/",
  server: {
    host: "127.0.0.1",
    proxy: {
      "^/(auth/(login|logout|me)|analytics(/(export|metrics|evaluations))?|documents|query|upload-doc)(\\?|$)":
        "http://127.0.0.1:8000",
    },
  },
  test: { include: ["tests/*.test.ts"] },
});
