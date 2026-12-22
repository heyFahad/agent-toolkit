'use strict';

const path = require('node:path');

// Shareable flat ESLint config implementing this toolkit's default JS/TS style.
// Designed to degrade gracefully: the rules below need no plugin at all.
// import/order, TypeScript parsing and the TSX-specific rule only activate if
// the target repo already has eslint-plugin-import / typescript-eslint
// installed - this config never fails to load just because those aren't present.

function tryRequire(name) {
  try {
    const resolved = require.resolve(name, { paths: [process.cwd(), __dirname] });
    return require(resolved);
  } catch {
    return null;
  }
}

const importPlugin = tryRequire('eslint-plugin-import');
// Under pnpm, a repo that installs only the typescript-eslint umbrella package
// can't resolve the two packages it wraps, so take them from the umbrella.
const tsPlugin =
  tryRequire('@typescript-eslint/eslint-plugin') ?? tryRequire('typescript-eslint')?.plugin;
const tsParser = tryRequire('@typescript-eslint/parser') ?? tryRequire('typescript-eslint')?.parser;

const JS_TS_FILES = ['**/*.js', '**/*.jsx', '**/*.ts', '**/*.tsx'];

const config = [
  {
    // Disable comments for rules only the project's own config turns on look
    // unused here, and --fix would delete them. Older ESLint 8 releases
    // only take a boolean here.
    linterOptions: { reportUnusedDisableDirectives: false },
  },
  {
    files: JS_TS_FILES,
    // ESLint's own parser rejects JSX unless told otherwise. The TypeScript
    // parser goes by the file extension instead.
    languageOptions: { parserOptions: { ecmaFeatures: { jsx: true } } },
    rules: {
      // Always brace conditionals and loops, even single-statement bodies,
      // followed by a blank line before the next statement.
      curly: ['error', 'all'],
      'padding-line-between-statements': [
        'error',
        { blankLine: 'always', prev: 'block-like', next: '*' },
      ],

      // Arrow functions use an explicit block body with an explicit return.
      'arrow-body-style': ['error', 'always'],

      // No leading/trailing-underscore identifiers, except Mongo's _id.
      'no-underscore-dangle': ['error', { allow: ['_id'] }],

      // Prefer object destructuring when pulling a single property off an
      // object (not enforced for arrays).
      'prefer-destructuring': [
        'error',
        { VariableDeclarator: { object: true, array: false } },
        { enforceForRenamedProperties: false },
      ],

      // parseInt only takes an explicit radix when it isn't the default (10).
      radix: ['error', 'as-needed'],

      // Prefer avoiding console.* in application code where the project
      // already has structured logging - this is a judgment call the
      // static rule can't make on its own (see the coding-style-defaults
      // skill), so it's a warning, not a hard error.
      'no-console': 'warn',
    },
  },
  {
    // jest.mock('x', () => ({...})) factory callbacks are the near-universal
    // Jest idiom for an implicit-return arrow - don't force a block body
    // there. ESLint has no callee-based exception, so this is a file-glob
    // approximation scoped to test files rather than the exact call site.
    files: ['**/*.test.*', '**/*.spec.*', '**/__mocks__/**'],
    rules: {
      'arrow-body-style': 'off',
    },
  },
];

if (importPlugin) {
  config.push({
    files: JS_TS_FILES,
    plugins: { import: importPlugin },
    rules: {
      // Import ordering: builtin -> external -> internal -> parent ->
      // sibling -> index, blank line between groups, alphabetized
      // case-insensitively within a group, react pinned first in external.
      'import/order': [
        'error',
        {
          groups: ['builtin', 'external', 'internal', 'parent', 'sibling', 'index'],
          'newlines-between': 'always',
          alphabetize: { order: 'asc', caseInsensitive: true },
          pathGroups: [{ pattern: 'react', group: 'external', position: 'before' }],
          pathGroupsExcludedImportTypes: ['react'],
        },
      ],
    },
  });
}

if (tsParser) {
  config.push({
    files: ['**/*.ts', '**/*.tsx'],
    languageOptions: { parser: tsParser },
  });

  // The fix for prefer-destructuring drops type annotations: it turns
  // `const a: string = b.a` into `const {a} = b`. Make the rule skip annotated
  // variables. It's changed in place rather than wrapped in a plugin so it keeps
  // its name, and a project's disable comments for it still work.
  const preferDestructuring = tryRequire('eslint/use-at-your-own-risk')?.builtinRules?.get(
    'prefer-destructuring',
  );

  if (preferDestructuring) {
    const { create } = preferDestructuring;

    preferDestructuring.create = (context) => {
      const listeners = create(context);

      return {
        ...listeners,
        VariableDeclarator(node) {
          if (!node.id.typeAnnotation) {
            listeners.VariableDeclarator(node);
          }
        },
      };
    };
  } else {
    config.push({
      files: ['**/*.ts', '**/*.tsx'],
      rules: { 'prefer-destructuring': 'off' },
    });
  }
}

if (tsPlugin && tsParser) {
  const noMisusedPromises = tsPlugin.rules['no-misused-promises'];

  config.push({
    // Register every rule, not just the one used below: ESLint reports a
    // disable comment that names a rule it can't find.
    files: ['**/*.ts', '**/*.tsx'],
    plugins: {
      '@typescript-eslint': {
        ...tsPlugin,
        rules: {
          ...tsPlugin.rules,
          'no-misused-promises': {
            ...noMisusedPromises,
            // Without type information the rule throws, so skip it.
            create(context) {
              const { parserServices } = context.sourceCode;

              // typescript-eslint 5 sets program even without type information.
              return parserServices?.program && parserServices.hasFullTypeInformation !== false
                ? noMisusedPromises.create(context)
                : {};
            },
          },
        },
      },
    },
  });

  config.push({
    // TSX/React projects: allow an async function as a JSX/DOM event-handler
    // attribute (e.g. onClick={async () => {...}}) without a false-positive
    // "misused promise" flag.
    files: ['**/*.tsx'],
    languageOptions: {
      parser: {
        ...tsParser,
        // The rule needs type information, but asking for it is a parse error
        // when no tsconfig covers the file. Parse without it in that case, so
        // the style rules still run.
        parseForESLint(code, options) {
          try {
            return tsParser.parseForESLint(code, {
              ...options,
              projectService: true,
              // The search for a tsconfig stops at this directory, and the hook
              // runs ESLint from the edited file's own directory.
              tsconfigRootDir: path.parse(process.cwd()).root,
            });
          } catch {
            return tsParser.parseForESLint(code, options);
          }
        },
      },
    },
    rules: {
      '@typescript-eslint/no-misused-promises': [
        'error',
        { checksVoidReturn: { attributes: false } },
      ],
    },
  });
}

module.exports = config;
