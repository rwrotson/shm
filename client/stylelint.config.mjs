/** @type {import('stylelint').Config} */
export default {
  extends: ['stylelint-config-standard'],
  rules: {
    // The panel's CSS is pixel-exact and written one rule per line; none of these style rules may reshape it.
    // Rules are compact one-liners with several declarations.
    'declaration-block-single-line-max-declarations': null,
    // Section comments and at-rules sit directly against the rule they describe.
    'comment-empty-line-before': null,
    'at-rule-empty-line-before': null,
    'rule-empty-line-before': null,
    'custom-property-empty-line-before': null,
    'declaration-empty-line-before': null,
    // Attribute selectors and font names keep the quotes the markup and fonts use.
    'selector-attribute-quotes': null,
    'font-family-name-quotes': null,
    // Keyword spelling the tests and DOM snapshots were recorded with (currentColor, crispEdges).
    'value-keyword-case': null,
    // `(min-width: N)` media queries are kept; the range notation is not worth touching measured layouts.
    'media-feature-range-notation': null,
    // -webkit-mask and -webkit-user-select/-font-smoothing are needed by the pixel rendering.
    'property-no-vendor-prefix': null,
    // `0px` is kept where a unit is needed inside calc() and similar.
    'length-zero-no-unit': null,
    // Cascade order is fixed by the import list in main.ts; reordering rules could change the panel.
    'no-descending-specificity': null,
    'declaration-block-no-redundant-longhand-properties': null,
  },
};
