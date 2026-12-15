import re
from decimal import Decimal, InvalidOperation
from datetime import datetime
from typing import Dict, List, Any, Optional, Tuple

class GSTNormalizer:
    GSTIN_REGEX = re.compile(r'^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$')

    @staticmethod
    def normalize_gstin(val: Any) -> Tuple[Optional[str], List[str]]:
        errors = []
        if not val or not isinstance(val, str) or str(val).strip() == '':
            return None, ['Missing GSTIN']
        cleaned = str(val).strip().upper()
        cleaned = re.sub(r'[^A-Z0-9]', '', cleaned)
        if not cleaned:
            return None, ['Empty GSTIN after cleaning']
        if not GSTNormalizer.GSTIN_REGEX.match(cleaned):
            errors.append(f'Invalid GSTIN format structure: {cleaned}')
        return cleaned, errors

    @staticmethod
    def normalize_invoice_number(val: Any) -> Tuple[Optional[str], List[str]]:
        errors = []
        if val is None:
            return None, ['Missing Invoice Number']
        # Trim unnecessary whitespace, keep case and general alphanumeric characters safely
        raw_str = str(val).strip()
        if not raw_str or raw_str.lower() in {'nan', '<na>', 'nat'}:
            return None, ['Missing Invoice Number']
        # We normalize by removing characters like slashes, dashes, spaces for duplicate identification
        # but we preserve the official version with leading zeros intact as normalized form.
        # Return standard trimmed version, and warning flags when collision can happen.
        return raw_str, errors

    @staticmethod
    def compute_stripped_invoice(val: str) -> str:
        # Removes common delimiters/separators to identify format collisions like INV-001 vs INV001
        return re.sub(r'[^A-Za-z0-9]', '', val).upper()

    @staticmethod
    def parse_date(val: Any) -> Tuple[Optional[str], List[str]]:
        errors = []
        if not val or str(val).strip() == '':
            return None, ['Missing Date']
        raw_date = str(val).strip()
        serial_match = re.fullmatch(r'(\d{5,7})(?:\.0+)?', raw_date)
        if serial_match:
            try:
                excel_serial = int(serial_match.group(1))
                if 1 <= excel_serial <= 2958465:
                    parsed_date = (datetime(1899, 12, 30) + __import__('datetime').timedelta(days=excel_serial)).strftime('%Y-%m-%d')
                    return parsed_date, []
            except (ValueError, OverflowError):
                pass
        # Support common formats
        formats = ['%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%Y/%m/%d', '%d-%b-%Y', '%d-%B-%Y']
        parsed_date = None
        for fmt in formats:
            try:
                dt = datetime.strptime(raw_date, fmt)
                # Detect ambiguous format where day/month might be flipped, e.g., 01/02/2023
                # If day <= 12 and month <= 12, flag as ambiguous warning
                ambiguity_warning = []
                if '/' in raw_date or '-' in raw_date:
                    parts = [int(x) for x in re.findall(r'\d+', raw_date)]
                    if len(parts) >= 2 and parts[0] <= 12 and parts[1] <= 12:
                        ambiguity_warning.append('Ambiguous date format - potential Day/Month flip risk')
                parsed_date = dt.strftime('%Y-%m-%d')
                return parsed_date, ambiguity_warning
            except ValueError:
                continue
        return None, [f'Unrecognized or invalid date format: {raw_date}']

    @staticmethod
    def normalize_monetary_value(val: Any, col_name: str) -> Tuple[Optional[Decimal], List[str]]:
        errors = []
        if val is None or str(val).strip() == '' or str(val).lower() == 'nan':
            return None, [f'Missing monetary value for {col_name}']
        if isinstance(val, Decimal):
            return val, []
        cleaned = str(val).strip().replace(',', '').replace('$', '').replace(' ', '')
        try:
            dec_val = Decimal(cleaned)
            return dec_val, []
        except InvalidOperation:
            return None, [f'Invalid malformed decimal value for {col_name}: {val}']

    def normalize_records(self, raw_records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        normalized_records = []
        # Stripped invoices mapping to detect collision formats (e.g. INV-001 vs INV001)
        stripped_to_originals = {}
        for r in raw_records:
            inv = r.get('invoice_number')
            if inv:
                stripped = self.compute_stripped_invoice(str(inv))
                if stripped not in stripped_to_originals:
                    stripped_to_originals[stripped] = set()
                stripped_to_originals[stripped].add(str(inv))

        for record in raw_records:
            norm_record = {}
            # Lineage Preservation
            norm_record['_metadata'] = record.get('_metadata', {}).copy()
            norm_record['raw_values'] = record.get('_metadata', {}).get('raw_values', {}).copy()
            
            # Track errors & warnings specifically for validation routing
            record_errors = []
            record_warnings = []
            
            # Normalize GSTIN
            gstin, gstin_errs = self.normalize_gstin(record.get('gstin'))
            norm_record['gstin'] = gstin
            record_errors.extend(gstin_errs)
            
            # Normalize Invoice Number
            invoice_num, inv_errs = self.normalize_invoice_number(record.get('invoice_number'))
            norm_record['invoice_number'] = invoice_num
            record_errors.extend(inv_errs)
            
            # Check format collisions
            if invoice_num:
                stripped = self.compute_stripped_invoice(invoice_num)
                originals = stripped_to_originals.get(stripped, set())
                if len(originals) > 1:
                    record_warnings.append(f'Invoice format collision risk: {invoice_num} matches similar pattern: {list(originals)}')
            
            # Normalize Date
            invoice_date, date_errs = self.parse_date(record.get('invoice_date'))
            norm_record['invoice_date'] = invoice_date
            # If we returned structural issues, put them in errors or warnings based on parsing status
            if date_errs:
                if invoice_date is None:
                    record_errors.extend(date_errs)
                else:
                    record_warnings.extend(date_errs)
            
            # Normalize Monetary Values
            for field in ['taxable_value', 'cgst', 'sgst', 'igst']:
                val, val_errs = self.normalize_monetary_value(record.get(field), field)
                norm_record[field] = val
                record_errors.extend(val_errs)
            
            # Setup quality routing
            if record_errors:
                norm_record['quality_status'] = 'NEEDS_REVIEW'
            elif record_warnings:
                norm_record['quality_status'] = 'NEEDS_REVIEW'
            else:
                norm_record['quality_status'] = 'CLEAN'
            
            norm_record['validation_errors'] = record_errors
            norm_record['validation_warnings'] = record_warnings
            normalized_records.append(norm_record)
        return normalized_records