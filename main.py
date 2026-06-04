import os
from parsers import WeChatParser, AlipayParser
from utils import FileUtils

def main():
    original_bill_dir = 'original_bill'
    output_dir = 'output'
    
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)
    
    members = FileUtils.get_member_folders(original_bill_dir)
    
    if not members:
        print('未找到家庭成员文件夹，请在original_bill目录下创建以成员姓名命名的文件夹')
        return
    
    all_bills = []
    all_family_card_bills = []
    all_non_income_expense_bills = []
    
    for member in members:
        print(f'正在处理成员: {member}')
        member_dir = os.path.join(original_bill_dir, member)
        wechat_files, alipay_files = FileUtils.get_bill_files(member_dir)
        
        for wechat_file in wechat_files:
            print(f'  解析微信账单: {os.path.basename(wechat_file)}')
            parser = WeChatParser(member)
            parser.parse(wechat_file)
            all_bills.extend(parser.bills)
            all_family_card_bills.extend(parser.family_card_bills)
        
        for alipay_file in alipay_files:
            print(f'  解析支付宝账单: {os.path.basename(alipay_file)}')
            parser = AlipayParser(member)
            parser.parse(alipay_file)
            all_bills.extend(parser.bills)
            all_family_card_bills.extend(parser.family_card_bills)
            all_non_income_expense_bills.extend(parser.non_income_expense_bills)
    
    print('\n保存整理后的账单...')
    bills_data = [bill.to_dict() for bill in all_bills]
    FileUtils.save_to_excel(
        bills_data, 
        os.path.join(output_dir, '整理后账单.xlsx'),
        columns=['账单简述', '日期', '收支', '分类', '金额', '所属成员']
    )
    
    if all_family_card_bills:
        print('保存亲情卡账单...')
        FileUtils.save_to_excel(
            all_family_card_bills,
            os.path.join(output_dir, '亲情卡.xlsx')
        )
    
    if all_non_income_expense_bills:
        print('保存不计收支账单...')
        FileUtils.save_to_excel(
            all_non_income_expense_bills,
            os.path.join(output_dir, '不计收支.xlsx')
        )
    
    print(f'\n处理完成！')
    print(f'共处理 {len(all_bills)} 条账单记录')
    if all_family_card_bills:
        print(f'亲情卡记录: {len(all_family_card_bills)} 条')
    if all_non_income_expense_bills:
        print(f'不计收支记录: {len(all_non_income_expense_bills)} 条')

if __name__ == '__main__':
    main()