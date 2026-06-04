from dataclasses import dataclass
from datetime import datetime

@dataclass
class Bill:
    description: str
    date: datetime
    income_expense: str
    category: str
    amount: float
    member: str
    
    def to_dict(self):
        return {
            '账单简述': self.description,
            '日期': self.date.strftime('%Y-%m-%d %H:%M'),
            '收支': self.income_expense,
            '分类': self.category,
            '金额': self.amount,
            '所属成员': self.member
        }