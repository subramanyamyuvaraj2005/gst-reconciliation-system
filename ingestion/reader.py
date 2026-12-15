import os
import csv
import pandas as pd
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Any, Tuple, Optional

class IngestionError(Exception):
    """Custom exception for critical ingestion blocks."""
    pass

class GSTIngestionReader:
    REQUIRED_PR_FIELDS = ['gstin', 'invoice_number', 'invoice_date', 'taxable_value', 'cgst', 'sgst', 'igst']
    REQUIRED_GSTR2B_FIELDS = ['gstin', 'invoice_number', 'invoice_date', 'taxable_value', 'cgst', 'sgst', 'igst']

    ALIASES = {
        'gstin': ['gstin', 'gst_id', 'gst_number', 'taxpayer_gstin', 'supplier_gstin', 'supplier gstin'],
        'invoice_number': ['invoice_number', 'invoice_no', 'inv_no', 'inv_num', 'invoice_num', 'document_number', 'document number', 'invoice number'],
        'invoice_date': ['invoice_date', 'invoice_dt', 'inv_date', 'inv_dt', 'document_date', 'invoice date'],
        'taxable_value': ['taxable_value', 'taxable_val', 'taxable_amt', 'taxable_amount', 'assessable_value', 'taxable value', 'taxable amount'],
        'cgst': ['cgst', 'cgst_amount', 'central_tax', 'central tax'],
        'sgst': ['sgst', 'sgst_amount', 'state_tax', 'state tax', 'utgst'],
        'igst': ['igst', 'igst_amount', 'integrated_tax', 'integrated tax'],
    }

    def __init__(self, filepath: str, source_type: str, sheet_name: Optional[str] = None):
        self.filepath = filepath
        self.source_type = source_type.upper()
        self.sheet_name = sheet_name
        self.errors = []
        self.warnings = []
        if self.source_type not in ['PR', 'GSTR2B']:
            raise IngestionError(f"Invalid source type: {source_type}.")

    def inspect_file(self) -> Dict[str, Any]:
        results = {'file_readable': False, 'sheet_names': [], 'empty_file': False, 'selected_sheet': None}
        if not os.path.exists(self.filepath):
            self.errors.append(f"File does not exist: {self.filepath}")
            return results
        if os.path.getsize(self.filepath) == 0:
            results['empty_file'] = True
            self.errors.append("The file is empty.")
            return results
        try:
            lower_path = self.filepath.lower()
            if lower_path.endswith(('.xlsx', '.xls')):
                xl = pd.ExcelFile(self.filepath)
                try:
                    results['sheet_names'] = xl.sheet_names
                    results['file_readable'] = True
                    if not xl.sheet_names:
                        results['empty_file'] = True
                        self.errors.append("The Excel workbook contains no sheets.")
                        return results
                    if not self.sheet_name:
                        self.sheet_name = xl.sheet_names[0]
                    results['selected_sheet'] = self.sheet_name
                finally:
                    xl.close()
            elif lower_path.endswith('.csv'):
                results['file_readable'] = True
                results['selected_sheet'] = 'N/A'
            else:
                self.errors.append(f"Unsupported extension: {self.filepath}")
                return results
        except Exception as e:
            self.errors.append(f"File unreadable: {str(e)}")
            return results
        return results

    def resolve_mappings(self, headers: List[str]) -> Dict[str, str]:
        resolved_mapping = {}
        required_fields = self.REQUIRED_PR_FIELDS if self.source_type == 'PR' else self.REQUIRED_GSTR2B_FIELDS
        cleaned_headers = [str(h).strip().lower() for h in headers if pd.notna(h)]
        if len(cleaned_headers) != len(set(cleaned_headers)):
            self.warnings.append("Duplicate column headers detected.")
        for target_field in required_fields:
            possible_aliases = self.ALIASES[target_field]
            matched_cols = [orig for orig in headers if pd.notna(orig) and str(orig).strip().lower() in possible_aliases]
            if len(matched_cols) > 1:
                self.errors.append(f"Ambiguous mapping for {target_field}. Matched multiple: {matched_cols}")
            elif len(matched_cols) == 1:
                resolved_mapping[target_field] = matched_cols[0]
            else:
                self.errors.append(f"Missing required column mapping for: {target_field}")
        return resolved_mapping

    def parse_decimal(self, value: Any, row_idx: int, col_name: str) -> Optional[Decimal]:
        if pd.isna(value):
            return None
        cleaned = str(value).strip().replace(',', '')
        if cleaned == '' or cleaned.lower() == 'nan':
            return None
        try:
            return Decimal(cleaned)
        except InvalidOperation:
            self.errors.append(f"Row {row_idx}: Column '{col_name}' has invalid numeric format: '{value}'")
            return None

    def load_and_validate(self) -> List[Dict[str, Any]]:
        inspection = self.inspect_file()
        if not inspection['file_readable']:
            return []
        try:
            lower_path = self.filepath.lower()
            if lower_path.endswith(('.xlsx', '.xls')):
                df = pd.read_excel(self.filepath, sheet_name=self.sheet_name, dtype=str)
            else:
                encoding = None
                for candidate in ('utf-8-sig', 'utf-8', 'cp1252'):
                    try:
                        with open(self.filepath, 'r', encoding=candidate, newline='') as handle:
                            sample = handle.read(8192)
                        encoding = candidate
                        break
                    except UnicodeDecodeError:
                        continue
                if encoding is None:
                    raise UnicodeDecodeError('csv', b'', 0, 1, 'Unsupported text encoding')

                delimiter = ','
                try:
                    dialect = csv.Sniffer().sniff(
                        sample,
                        delimiters=',;\t|',
                    )
                    delimiter = dialect.delimiter
                except csv.Error:
                    delimiter = ','
                df = pd.read_csv(
                    self.filepath,
                    dtype=str,
                    encoding=encoding,
                    sep=delimiter,
                )
        except Exception as e:
            self.errors.append(f"Error reading data block: {str(e)}")
            return []
        headers = list(df.columns)
        if df.empty and self.source_type == 'GSTR2B':
            mappings = self.resolve_mappings(headers)
            if self.errors:
                return []
            return []
        if df.empty:
            self.errors.append("The file is empty.")
            return []
        mappings = self.resolve_mappings(headers)
        if len(self.errors) > 0:
            return []
        ingested_rows = []
        for idx, row in df.iterrows():
            row_num = idx + 2
            row_status = 'SUCCESS'
            parsed_data = {}
            internal_id = f"{self.source_type}_{os.path.basename(self.filepath)}_{self.sheet_name or 'Default'}_{row_num}"
            parsed_data['_metadata'] = {
                'source_file': os.path.basename(self.filepath),
                'sheet_name': self.sheet_name,
                'source_row_num': row_num,
                'internal_id': internal_id,
                'raw_values': {}
            }
            for field in ['taxable_value', 'cgst', 'sgst', 'igst']:
                raw_val = row[mappings[field]]
                parsed_data['_metadata']['raw_values'][field] = raw_val
                parsed_data[field] = self.parse_decimal(raw_val, row_num, mappings[field])
            for field in ['gstin', 'invoice_number', 'invoice_date']:
                raw_val = row[mappings[field]]
                parsed_data['_metadata']['raw_values'][field] = raw_val
                parsed_data[field] = str(raw_val).strip() if pd.notna(raw_val) else None
            parsed_data['status'] = row_status
            ingested_rows.append(parsed_data)
        return ingested_rows