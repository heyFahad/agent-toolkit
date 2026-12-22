// The house style passes parseInt a radix only when it isn't 10. The built-in
// radix rule can't check that: it demands a radix everywhere. This reports and
// doesn't fix, since parseInt('0x1f') and parseInt('0x1f', 10) differ.

function isShadowed(scope, name) {
  for (let current = scope; current; current = current.upper) {
    if (current.set.get(name)?.defs.length) {
      return true;
    }
  }

  return false;
}

const redundantRadix = {
  meta: { type: 'suggestion', schema: [] },
  create(context) {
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
          !isShadowed(context.sourceCode.getScope(node), root.name)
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
  rules: { 'redundant-radix': redundantRadix },
};
