FROM ghcr.io/docling-project/docling-serve:v1.40.0

# The upstream image bakes layout, tableformer, picture_classifier, rapidocr and
# easyocr, but not CodeFormula (needed by DOCLING_DO_FORMULA_ENRICHMENT). Adding
# it here ties the whole model set to the image version: no named volume shadows
# the cache, so an upgrade can never leave artifacts the new docling cannot read.
RUN docling-tools models download code_formula -o /opt/app-root/src/.cache/docling/models
