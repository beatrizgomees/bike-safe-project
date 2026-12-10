
class FonteLista:
    def __init__(self, dados):
        self.dados = dados

    def buscar_dados(self, *args, **kwargs):
        return self.dados


class FonteAcidentes(FonteLista):
    def filtrar_acidentes_com_bike(self, dados):
        return [d for d in dados if d.get("_com_bike")]


class FonteRede:
    def __init__(self, trechos):
        self.trechos = trechos

    def buscar_trechos(self):
        return self.trechos