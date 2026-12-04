import ts from 'typescript';
/** A render-derived primitive gate must dominate every protected mount read. */
export function renderDerivedGateEffects(source, gateName) {
  const file = ts.createSourceFile('panel.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const errors = [];
  let matched = false;
  const walk = (node, fn) => { fn(node); ts.forEachChild(node, child => walk(child, fn)); };
  const ownerOf = node => {
    for (let parent=node.parent; parent; parent=parent.parent) if (ts.isFunctionLike(parent)) return parent;
    return null;
  };
  const unconditionalInOwner = (statement, owner) => {
    for (let child=statement, parent=statement.parent; parent && parent!==owner; child=parent, parent=parent.parent) {
      if (ts.isBlock(parent)) continue;
      if (ts.isTryStatement(parent) && parent.tryBlock===child) continue;
      return false;
    }
    return true;
  };
  const within = (node, ancestor) => {
    for (let parent=node.parent; parent; parent=parent.parent) if (parent===ancestor) return true;
    return false;
  };
  const gateDeclarations = [];
  walk(file, node => {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.name.text===gateName
      && node.initializer && ts.isCallExpression(node.initializer) && ts.isIdentifier(node.initializer.expression)
      && node.initializer.expression.text==='workspaceGateState') gateDeclarations.push(node);
  });
  walk(file, node => {
    if (!ts.isCallExpression(node) || !ts.isIdentifier(node.expression) || node.expression.text !== 'useEffect') return;
    const [effect, dependencies] = node.arguments;
    if (!effect || !ts.isArrowFunction(effect) || !ts.isBlock(effect.body)) return;
    if (!gateDeclarations.some(declaration => ownerOf(declaration)===ownerOf(effect) && declaration.getStart()<effect.getStart())) return;
    const reads = [];
    walk(effect.body, child => {
      if (ts.isCallExpression(child) && ts.isIdentifier(child.expression)
        && /^(?:apiFetch|fetchTimeline|fetchSeries|fetchPlanView|load[A-Z]\w*)$/.test(child.expression.text)) reads.push(child);
    });
    if (!reads.length) return;
    matched = true;
    if (!dependencies || !ts.isArrayLiteralExpression(dependencies) || !dependencies.elements.some(dep => ts.isIdentifier(dep) && dep.text === gateName)) errors.push('protected load effect must depend on the render-derived workspace gate');
    for (const read of reads) {
      const owner = ownerOf(read);
      const guards = [];
      if (owner && ts.isBlock(owner.body)) walk(owner.body, statement => {
        if (!ts.isIfStatement(statement) || ownerOf(statement)!==owner || !unconditionalInOwner(statement,owner) || !within(read,statement.parent) || statement.getEnd() >= read.getStart()) return;
        const c = statement.expression;
        if (!ts.isBinaryExpression(c) || c.operatorToken.kind !== ts.SyntaxKind.ExclamationEqualsEqualsToken
          || !ts.isIdentifier(c.left) || c.left.text !== gateName || !ts.isStringLiteral(c.right) || c.right.text !== 'ready') return;
        const branch = statement.thenStatement;
        if (ts.isBlock(branch) && ts.isReturnStatement(branch.statements[branch.statements.length-1])) guards.push(statement);
      });
      if (!guards.length) errors.push(`${read.expression.text} must follow a same-function early return when the workspace gate is not ready`);
    }
  });
  return { matched, errors };
}
