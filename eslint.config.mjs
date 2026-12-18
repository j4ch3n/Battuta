import js from "@eslint/js";
import { defineConfig, globalIgnores } from "eslint/config";
import prettier from "eslint-config-prettier";
import globals from "globals";
import tseslint from "typescript-eslint";

export default defineConfig(
  globalIgnores([
    "**/node_modules/**",
    "**/vendor/**",
    "skills-hub/**/{references,tools}/**",
    "**/.venv/**",
    "**/.pi/**",
    ".memory-spike/**",
    "supabase/**",
    "dist/**",
    "**/coverage/**",
    ".reports/**",
  ]),
  {
    files: ["**/*.{js,mjs,cjs}"],
    extends: [js.configs.recommended],
    languageOptions: { globals: globals.node },
  },
  {
    files: [
      "artifact-service/src/battuta_artifacts/assets/*.js",
      "artifact-service/src/battuta_artifacts/starter/**/*.js",
      "artifact-service/src/battuta_artifacts/starters/private-app/*.js",
    ],
    languageOptions: { globals: globals.browser },
  },
  {
    files: [
      "agent-mail/**/*.ts",
      "project-spec/**/*.ts",
      "usage-report/**/*.ts",
      "location-client/**/*.ts",
      "assignment-watch/**/*.ts",
      "memory-client/**/*.ts",
      "spark-client/**/*.ts",
      "web-capture/**/*.ts",
      "assignment-worker/**/*.ts",
    ],
    extends: [js.configs.recommended, tseslint.configs.recommendedTypeChecked],
    languageOptions: {
      globals: globals.node,
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
    rules: {
      "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_" }],
    },
  },
  prettier,
);
