import pandas as pd
from datetime import datetime
from models.bill import Bill

class AlipayParser:
    def __init__(self, member_name: str):
        self.member_name = member_name
        self.bills = []
        self.family_card_bills = []
        self.non_income_expense_bills = []
        self.yuebao_records = []
    
    def parse(self, file_path: str):
        skip_rows = 0
        with open(file_path, 'r', encoding='gbk') as f:
            for idx, line in enumerate(f):
                if '交易时间' in line:
                    skip_rows = idx
                    break
        
        df = pd.read_csv(file_path, skiprows=skip_rows, encoding='gbk')
        
        for _, row in df.iterrows():
            if pd.isna(row.get('交易时间')):
                continue
            
            income_expense = str(row.get('收/支', ''))
            product_desc = str(row.get('商品说明', ''))
            transaction_status = str(row.get('交易状态', ''))
            
            if '亲情卡' in product_desc:
                self.family_card_bills.append(row.to_dict())
                continue
            
            if transaction_status == '交易关闭':
                continue
            
            if income_expense == '不计收支':
                if '余额宝' in product_desc and '收益发放' in product_desc:
                    self.yuebao_records.append(row)
                    continue
                elif transaction_status == '退款成功':
                    income_expense = '支出'
                else:
                    self.non_income_expense_bills.append(row.to_dict())
                    continue
            
            bill = self._create_bill(row, income_expense)
            if bill:
                self.bills.append(bill)
        
        if self.yuebao_records:
            self._process_yuebao_records()
    
    def _create_bill(self, row, income_expense: str):
        description = f"{row.get('交易对方', '')}-{row.get('商品说明', '')}"
        
        date_str = str(row.get('交易时间', ''))
        try:
            date = datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
        except:
            return None
        
        category = str(row.get('交易分类', ''))
        
        amount_str = str(row.get('金额', '0'))
        amount = self._parse_amount(amount_str)
        
        if amount == 0:
            return None
        
        return Bill(
            description=description,
            date=date,
            income_expense=income_expense,
            category=category,
            amount=amount,
            member=self.member_name
        )
    
    def _parse_amount(self, amount_str: str) -> float:
        try:
            amount_str = amount_str.replace('¥', '').replace(',', '').replace('￥', '').strip()
            return float(amount_str)
        except:
            return 0.0
    
    def _process_yuebao_records(self):
        if not self.yuebao_records:
            return
        
        first_record = self.yuebao_records[0]
        date_str = str(first_record.get('交易时间', ''))
        try:
            date = datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
        except:
            return
        
        total_amount = 0
        for record in self.yuebao_records:
            amount_str = str(record.get('金额', '0'))
            amount = self._parse_amount(amount_str)
            total_amount += amount
        
        bill = Bill(
            description='余额宝收益',
            date=date,
            income_expense='收入',
            category='理财收入',
            amount=total_amount,
            member=self.member_name
        )
        
        self.bills.append(bill)