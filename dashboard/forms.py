from django import forms


class TicketForm(forms.Form):
    subject = forms.CharField(max_length=300)
    body = forms.CharField(widget=forms.Textarea(attrs={"rows": 6}))
    requester_email = forms.EmailField()


class KnowledgeDocForm(forms.Form):
    title = forms.CharField(max_length=300)
    content = forms.CharField(widget=forms.Textarea(attrs={"rows": 8}))


class ApiKeyForm(forms.Form):
    name = forms.CharField(max_length=100)
