// The house rules that need more than an existing rule gives. Two of them wrap
// a rule to leave out the cases where its autofix would change what code does.

import { builtinRules } from 'eslint/use-at-your-own-risk';
import importX from 'eslint-plugin-import-x';

const destructuring = builtinRules.get('prefer-destructuring');
const importOrder = importX.rules.order;

// Oxlint only applies a disable comment that uses a rule's name here. These two
// apply the ones a project wrote for the same rule under its usual names.
function parseDirectives(sourceCode, names) {
  return sourceCode.getAllComments().flatMap((comment) => {
    const match = /^\s*(?:eslint|oxlint)-(disable-next-line|disable-line|disable|enable)(?![\w-])(.*)/s.exec(
      comment.value,
    );

    if (!match) {
      return [];
    }

    const rules = match[2]
      .split(/\s--/)[0]
      .split(',')
      .map((rule) => {
        return rule.trim();
      })
      .filter(Boolean);
    const applies = names.some((name) => {
      return rules.includes(name);
    });

    return applies || (match[1] === 'enable' && !rules.length)
      ? [{ kind: match[1], start: comment.loc.start.line, end: comment.loc.end.line }]
      : [];
  });
}

function isDisabled(directives, line) {
  let disabled = false;

  for (const { kind, start, end } of directives) {
    if (
      (kind === 'disable-next-line' && line === end + 1) ||
      (kind === 'disable-line' && line === start)
    ) {
      return true;
    }

    if ((kind === 'disable' || kind === 'enable') && end <= line) {
      disabled = kind === 'disable';
    }
  }

  return disabled;
}

function isShadowed(scope, name) {
  for (let current = scope; current; current = current.upper) {
    if (current.set.get(name)?.defs.length) {
      return true;
    }
  }

  return false;
}

// Bundlers replace the exact text process.env.NAME, import.meta.env and the like,
// and TypeScript rejects destructuring a const enum. An enum can't be told from
// the outside, so skip anything named like one.
function isUnsafeSource(node) {
  switch (node.type) {
    case 'MetaProperty':
      return true;
    case 'Identifier':
      return node.name === 'process' || /^[A-Z]/.test(node.name);
    case 'MemberExpression':
      return node.property.name === 'env' && isUnsafeSource(node.object);
    case 'ParenthesizedExpression':
    case 'TSAsExpression':
    case 'TSNonNullExpression':
    case 'TSSatisfiesExpression':
    case 'TSTypeAssertion':
      return isUnsafeSource(node.expression);
    default:
      return false;
  }
}

const preferDestructuring = {
  meta: destructuring.meta,
  create(context) {
    const { sourceCode } = context;
    const listeners = destructuring.create(context);
    const directives = parseDirectives(sourceCode, [
      'prefer-destructuring',
      '@typescript-eslint/prefer-destructuring',
    ]);

    return {
      VariableDeclarator(node) {
        const isUnsafe =
          // The fix would delete the annotation.
          node.id.typeAnnotation ||
          (node.init?.type === 'MemberExpression' && isUnsafeSource(node.init.object));

        if (!isUnsafe && !isDisabled(directives, node.loc.start.line)) {
          listeners.VariableDeclarator(node);
        }
      },
    };
  },
};

// const tracer = require('./tracer').init(): moving it changes when init runs.
function usesRequireResult(node) {
  let current = node;
  let depth = 0;

  while (current?.type === 'CallExpression' || current?.type === 'MemberExpression') {
    if (current.type === 'CallExpression') {
      if (current.callee.name === 'require') {
        return depth > 0;
      }

      depth += 1;
    }

    current = current.type === 'CallExpression' ? current.callee : current.object;
  }

  return false;
}

const order = {
  meta: importOrder.meta,
  create(context) {
    const { sourceCode } = context;
    // Any import can move past a marked one, so one comment covers the file.
    const isMarked =
      parseDirectives(sourceCode, ['import/order', 'import-x/order']).some(({ kind }) => {
        return kind !== 'enable';
      }) ||
      sourceCode.getAllComments().some(({ value }) => {
        return /^\s*eslint\s.*\bimport(-x)?\/order["']?\s*:\s*\[?\s*["']?(off|0)\b/s.test(value);
      });
    const runsCode = sourceCode.ast.body.some((statement) => {
      return (
        statement.type === 'VariableDeclaration' &&
        statement.declarations.some(({ init }) => {
          return usesRequireResult(init);
        })
      );
    });

    return isMarked || runsCode ? {} : importOrder.create(context);
  },
};

// The built-in radix rule demands a radix everywhere; the house style leaves
// out 10. This reports and doesn't fix, since parseInt('0x1f') and
// parseInt('0x1f', 10) differ.
const redundantRadix = {
  meta: { type: 'suggestion', schema: [] },
  create(context) {
    const { sourceCode } = context;
    const directives = parseDirectives(sourceCode, ['radix']);

    return {
      CallExpression(node) {
        const { callee, arguments: args } = node;
        const isMember = callee.type === 'MemberExpression' && !callee.computed;
        const root = isMember ? callee.object : callee;
        const isParseInt = isMember
          ? root.name === 'Number' && callee.property.name === 'parseInt'
          : root.name === 'parseInt';

        if (
          isParseInt &&
          args[1]?.value === 10 &&
          !isShadowed(sourceCode.getScope(node), root.name) &&
          !isDisabled(directives, node.loc.start.line) &&
          !isDisabled(directives, args[1].loc.start.line)
        ) {
          context.report({
            node: args[1],
            message: 'Leave out the radix when it is 10, unless the text can start with 0x.',
          });
        }
      },
    };
  },
};

export default {
  meta: { name: 'coding-style' },
  rules: {
    order,
    'prefer-destructuring': preferDestructuring,
    'redundant-radix': redundantRadix,
  },
};
