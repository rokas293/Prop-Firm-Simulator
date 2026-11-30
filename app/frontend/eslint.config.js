import js from '@eslint/js'
import { defineConfig } from 'eslint/config'
import reactHooks from 'eslint-plugin-react-hooks'
import globals from 'globals'
import tseslint from 'typescript-eslint'

export default defineConfig([
  { ignores: ['dist', 'node_modules', '**/*.tsbuildinfo'] },
  js.configs.recommended,
  tseslint.configs.recommended,
  { files: ['**/*.{ts,tsx}'], languageOptions: { globals: globals.browser } },
  {
    // Only the two classic hooks rules: the source already carries 32 `eslint-disable react-hooks/exhaustive-deps`
    // comments, so the plugin has to be loaded for them to mean anything.
    files: ['**/*.{ts,tsx}'],
    plugins: { 'react-hooks': reactHooks },
    rules: { 'react-hooks/rules-of-hooks': 'error', 'react-hooks/exhaustive-deps': 'warn' },
  },
  { files: ['vite.config.ts', 'eslint.config.js'], languageOptions: { globals: globals.node } },
  {
    // BASELINE (v0.1): rules that already fail in the existing source are "warn" so CI fails on errors only.
    // Nothing was fixed. To clean up: fix a rule's warnings, then delete its line here (it returns to "error").
    files: ['**/*.{ts,tsx}'],
    rules: {
      '@typescript-eslint/no-unused-vars': 'warn',   // 4 at baseline
    },
  },
])
