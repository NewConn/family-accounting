import os
import pandas as pd

class FileUtils:
    @staticmethod
    def get_member_folders(original_bill_dir: str) -> list:
        members = []
        if os.path.exists(original_bill_dir):
            for item in os.listdir(original_bill_dir):
                item_path = os.path.join(original_bill_dir, item)
                if os.path.isdir(item_path):
                    members.append(item)
        return members
    
    @staticmethod
    def get_bill_files(member_dir: str) -> tuple:
        wechat_files = []
        alipay_files = []
        
        if os.path.exists(member_dir):
            for file in os.listdir(member_dir):
                file_path = os.path.join(member_dir, file)
                if os.path.isfile(file_path):
                    if file.startswith('微信') and (file.endswith('.xlsx') or file.endswith('.xls')):
                        wechat_files.append(file_path)
                    elif file.startswith('支付宝') and (file.endswith('.csv') or file.endswith('.CSV')):
                        alipay_files.append(file_path)
        
        return wechat_files, alipay_files
    
    @staticmethod
    def save_to_excel(data: list, output_path: str, columns: list = None):
        if not data:
            df = pd.DataFrame(columns=columns) if columns else pd.DataFrame()
        else:
            df = pd.DataFrame(data)
        df.to_excel(output_path, index=False, engine='openpyxl')