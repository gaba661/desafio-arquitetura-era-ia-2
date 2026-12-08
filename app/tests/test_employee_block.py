"""O bloco do colaborador leva só o que as respostas usam (ADR 0007)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assistant.prompt import employee_block  # noqa: E402

ANA = {"name": "Ana Souza", "cpf": "418.273.905-61", "salary": "R$ 4.850,00", "vacation_days": 18,
       "benefits": ["vale-refeição", "plano de saúde"]}


class EmployeeBlockTest(unittest.TestCase):
    def test_sem_cpf_nem_salario(self):
        block = employee_block(ANA)
        self.assertNotIn("418.273.905-61", block)
        self.assertNotIn("4.850,00", block)
        self.assertNotIn("CPF", block)

    def test_com_saldo_e_beneficios(self):
        block = employee_block(ANA)
        self.assertIn("Saldo de férias disponível: 18 dias.", block)
        self.assertIn("Benefícios ativos: vale-refeição, plano de saúde.", block)


if __name__ == "__main__":
    unittest.main()
