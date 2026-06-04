import pandas as pd
import re
from datetime import datetime
from models.bill import Bill

class WeChatParser:
    def __init__(self, member_name: str):
        self.member_name = member_name
        self.bills = []
        self.family_card_bills = []
    
    def parse(self, file_path: str):
        skip_rows = 0
        with open(file_path, 'rb') as f:
            import openpyxl
            wb = openpyxl.load_workbook(f, read_only=True)
            ws = wb.active
            for idx, row in enumerate(ws.iter_rows(values_only=True)):
                if '交易时间' in row:
                    skip_rows = idx
                    break
        
        df = pd.read_excel(file_path, skiprows=skip_rows, engine='openpyxl')
        
        for _, row in df.iterrows():
            if pd.isna(row.get('交易时间')):
                continue
            
            transaction_type = str(row.get('交易类型', ''))
            
            if '亲属卡交易' in transaction_type:
                self.family_card_bills.append(row.to_dict())
                continue
            
            current_status = str(row.get('当前状态', ''))
            
            if current_status == '已全额退款':
                continue
            
            description = f"{row.get('交易对方', '')}-{row.get('商品', '')}"
            
            date_str = str(row.get('交易时间', ''))
            try:
                date = datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
            except:
                continue
            
            income_expense = str(row.get('收/支', ''))
            
            category = transaction_type
            
            amount_str = str(row.get('金额(元)', '0'))
            amount = self._parse_amount(amount_str)
            
            if '已退款' in current_status and '已全额退款' not in current_status:
                refund_match = re.search(r'[\d.]+', current_status)
                if refund_match:
                    refund_amount = float(refund_match.group())
                    amount = amount - refund_amount
            
            if amount == 0:
                continue
            
            bill = Bill(
                description=description,
                date=date,
                income_expense=income_expense,
                category=category,
                amount=amount,
                member=self.member_name
            )
            
            self.bills.append(bill)
    
    def _parse_amount(self, amount_str: str) -> float:
        try:
            amount_str = amount_str.replace('¥', '').replace(',', '').replace('￥', '').strip()
            return float(amount_str)
        except:
            return 0.0