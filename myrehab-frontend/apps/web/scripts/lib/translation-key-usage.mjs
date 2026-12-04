import ts from 'typescript';

/** Existing indirect copy owners distinguish fixed key/fallback tuples from
 * navigation string[] records. Read syntax, never infer keys from prose. */
export function translationKeyUsage(source, filename, { dataRecords = false, tupleRecords = false } = {}) {
  const tree = ts.createSourceFile(filename, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found = [];
  const literal = node => node && ts.isStringLiteralLike(node) ? node.text : null;
  const add = node => {
    const key = literal(node);
    if (key !== null) found.push({ key, line: tree.getLineAndCharacterOfPosition(node.getStart(tree)).line + 1 });
  };
  const unwrap = node => {
    while (node && (ts.isAsExpression(node) || ts.isSatisfiesExpression(node) || ts.isParenthesizedExpression(node))) node = node.expression;
    return node;
  };
  const tuple = type => {
    if (type && ts.isTypeOperatorNode(type) && type.operator === ts.SyntaxKind.ReadonlyKeyword) return tuple(type.type);
    return type && ts.isTupleTypeNode(type) && type.elements.length === 2
      && type.elements.every(element => element.kind === ts.SyntaxKind.StringKeyword);
  };
  const copyRecord = type => {
    if (!type || !ts.isTypeReferenceNode(type) || !ts.isIdentifier(type.typeName)) return false;
    if (type.typeName.text === 'Readonly' && type.typeArguments?.length === 1) return copyRecord(type.typeArguments[0]);
    return type.typeName.text === 'Record' && type.typeArguments?.length === 2 && tuple(type.typeArguments[1]);
  };
  const visit = node => {
    if (ts.isCallExpression(node)) {
      const name = ts.isIdentifier(node.expression) ? node.expression.text
        : ts.isPropertyAccessExpression(node.expression) ? node.expression.name.text : null;
      if (['t', 'ui'].includes(name) && node.arguments.length >= 2) add(node.arguments[0]);
    }
    if (dataRecords && ts.isObjectLiteralExpression(node)) {
      const properties = node.properties.filter(ts.isPropertyAssignment);
      const name = property => ts.isIdentifier(property.name) || ts.isStringLiteralLike(property.name) ? property.name.text : '';
      const key = properties.find(property => name(property) === 'key');
      const fallback = properties.find(property => name(property) === 'fallback');
      if (key && fallback && literal(fallback.initializer) !== null) add(key.initializer);
    }
    if (tupleRecords && ts.isVariableDeclaration(node) && copyRecord(node.type)) {
      const owner = unwrap(node.initializer);
      if (owner && ts.isObjectLiteralExpression(owner)) for (const property of owner.properties) {
        if (!ts.isPropertyAssignment(property)) continue;
        const value = unwrap(property.initializer);
        if (value && ts.isArrayLiteralExpression(value) && value.elements.length === 2
            && literal(value.elements[1]) !== null) add(value.elements[0]);
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(tree);
  return found;
}

export function missingTranslations(usage, corpora) {
  return usage.flatMap(item => {
    const absentIn = [...corpora].filter(([, words]) => !Object.hasOwn(words, item.key)).map(([locale]) => locale);
    return absentIn.length ? [{ ...item, absentIn, everywhere: absentIn.length === corpora.size }] : [];
  });
}
